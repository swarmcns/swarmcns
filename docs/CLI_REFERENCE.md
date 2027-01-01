# SwarmCNS™ CLI Reference

Complete command-line and MCP profile reference for **SwarmCNS™ (`CNS`)** (`cns` / `swarmcns` / `python3 cns/epic.py`). Your coding agents run most card lifecycle commands automatically once wired to `cns/CNS_AGENT_RULES.md`; use this reference to launch Dashboards, inspect or steer work, run health and security checks, manage Metaswarms, or script automations.

## Table of Contents

1. [Dashboard, Multi-Repo Portfolio & Public Export](#dashboard-multi-repo-portfolio--public-export)
2. [Epic & Card Lifecycle (What Agents Run Automatically)](#epic--card-lifecycle-what-agents-run-automatically)
3. [Templates, Blueprints & Owner Inbox](#templates-blueprints--owner-inbox)
4. [Metaswarm Board, Chains, Follow-Ons, Reservations, Pause / Resume & Crash Recovery](#metaswarm-board-chains-follow-ons-reservations-pause--resume--crash-recovery)
5. [Ambient Cross-Chat Discovery & Governed OpenAPI 3.x Bridge](#ambient-cross-chat-discovery--governed-openapi-3x-bridge)
6. [Health Checks, Validation, Rule Linting & Upgrades](#health-checks-validation-rule-linting--upgrades)
7. [Privacy Hooks, Git Blob Scans & Public Audits](#privacy-hooks-git-blob-scans--public-audits)
8. [Zero-Trust Security, Device Budgets, Sandbox & Team Governance](#zero-trust-security-device-budgets-sandbox--team-governance)
9. [Native MCP Server, Master Orchestrator & Optional Modules](#native-mcp-server-master-orchestrator--optional-modules)
10. [Storage Substrate SPI, `cns resolve` & Tri-State Scope Flags](#storage-substrate-spi-cns-resolve--tri-state-scope-flags)
11. [Universal Cloud & Remote Agents (`cns cloud`, `cns mcp token`, `cns brief --cloud`)](#universal-cloud--remote-agents-cns-cloud-cns-mcp-token-cns-brief---cloud)
12. [Hyperscale Scaling, Shared Cortex, Merge Trains & Simulation (`cns scale`, `cns index`, `cns board digest`, `cns cortex`, `cns merge-train`, `cns sim-scale`)](#hyperscale-scaling-shared-cortex-merge-trains--simulation)
13. [Portable Single-Namespace Kubernetes Deployment (`cns deploy`)](#portable-single-namespace-kubernetes-deployment-cns-deploy)
14. [Multi-Repo Self-Org, Session Title, Modular Rules, Hooks & Attention (`v2.19.0`)](#multi-repo-self-org-session-title-modular-rules-hooks--attention-v2190)
15. [Human `/recap`, Anti-YOLO Decision Briefs & Cross-Session Finder](#human-recap-anti-yolo-decision-briefs--cross-session-finder)
16. [Least-Privilege MCP Profiles & Tool Tiers](#least-privilege-mcp-profiles--tool-tiers)

---

## Dashboard, Multi-Repo Portfolio & Public Export

```sh
# Launch read-only or writable local Dashboard (strictly loopback 127.0.0.1)
python3 cns/epic.py site serve --port 8765
python3 cns/epic.py site serve --writable --port 8765

# Opt-in always-on loopback Dashboard service (macOS launchd / Linux systemd --user; auto-restarts on ~/.cns upgrade)
cns site service install --port 8765
cns site service install --repos /path/to/repo-a /path/to/repo-b --port 8765
cns site service status
cns site service restart
cns site service uninstall

# Serve multiple repositories in one Multi-Repo Portfolio switcher
~/.cns/bin/cns site serve --repos /path/to/repo-a /path/to/repo-b --writable-repos repo-a repo-b --port 8765

# Build a static single-file HTML snapshot, zero-CDN build replay + SVG card, or allowlist-only Public Progress Portal
python3 cns/epic.py site build --out .cns-site/index.html
python3 cns/epic.py replay --out .cns-site/build-replay.html --svg-out .cns-site/build-replay.svg
python3 cns/epic.py site export-public --out ./public-status --with-embed
```

[↑ Back to Top](#table-of-contents)

---

## Epic & Card Lifecycle (What Agents Run Automatically)

```sh
# Zero-config Thin-Repo onboarding (default: runtime: cli, <80 lines, zero .py, sync.auto_refs: true), optional flags & consent-first zero-diff join
cns init --repo .
cns init --repo . --profile full
cns init --purpose coding,lean,research
cns init --wizard
cns init --scaffold-action-policy
cns init --with-starter
cns init --no-auto-sync
cns init --all-clients
cns init --posture public
cns init --vendor
cns join --read-only
cns join --agent laptop-2 --yes
cns join --share 25 --check-lane
cns join --invite "cns-invite://v1/..."
cns join --setup-ide
cns upgrade-profile full --dry-run
cns upgrade-profile full --apply
cns upgrade-profile light --apply
cns hints list
cns hints dismiss cross_model_qa

# Preflight coherence gate (<200ms Tier-1 Light / opt-in Tier-2 Deep), daily activity, provenance coverage, stale rerun & Devcontainer QA
python3 cns/epic.py preflight --epics specs/EPIC_001_APP --json
python3 cns/epic.py preflight --epics specs/EPIC_001_APP --deep --json
python3 cns/epic.py today --since 24h --json
python3 cns/epic.py find --since 7d --json
python3 cns/epic.py knowledge coverage --json
python3 cns/epic.py stale --rerun --dry-run --json
python3 cns/epic.py qa-gate devcontainer S1-01 --epic specs/EPIC_001_APP --image python:3.12-slim --json

# Bootstrap a new epic, recall related history, or inspect what is ready right now
python3 cns/epic.py init --epic specs/EPIC_001_APP --id EPIC_001_APP --title "Core App Launch"
python3 cns/epic.py recall "auth token" --limit 12
python3 cns/epic.py recall --backfill-hebbian --json
python3 cns/epic.py find --status open --epics --json
python3 cns/epic.py find "auth token" --status open --severity P0 --json
python3 cns/epic.py bug --repo /path/to/repo --title "Fix crash on reload" --severity P0 --scope "Repro steps" --json
python3 cns/epic.py ready --epic specs/EPIC_001_APP
python3 cns/epic.py brief S1-01 --epic specs/EPIC_001_APP

# Create work cards, first-class bugs, or renumber offline duplicate IDs
python3 cns/epic.py new S1-02 --epic specs/EPIC_001_APP --stage S1 --title "Implement auth middleware" --depends-on S1-01
python3 cns/epic.py bug --epic specs/EPIC_001_APP --title "Token refresh race" --severity P1
python3 cns/epic.py renumber S1-02 S1-09 --epic specs/EPIC_001_APP

# Atomically claim with declared file ownership (same working tree hard-refuses overlaps by default; pass --strict-paths or set strict_path_locks: true in cns_repo_config.yaml to hard-refuse across separate worktrees too; pass --recall or set recall.on_claim: true to surface Related Memory; advisory warnings surface in CLI stderr, --json, and MCP cns_claim)
python3 cns/epic.py claim S1-01 --agent antigravity-1 --epic specs/EPIC_001_APP --owns-paths src/app.py
python3 cns/epic.py claim S1-02 --agent antigravity-2 --epic specs/EPIC_001_APP --worktree auto --strict-paths --recall
python3 cns/epic.py worktree list
python3 cns/epic.py rewind S1-02 --epic specs/EPIC_001_APP --reason "Retry cleanly with Negative Memory"
python3 cns/epic.py comment S1-01 --epic specs/EPIC_001_APP --by antigravity-1 --message "API contract verified"
python3 cns/epic.py release S1-01 --agent antigravity-1 --status done --note "Verified tests" --epic specs/EPIC_001_APP
python3 cns/epic.py promote IDE-01 --from-epic specs/EPIC_001_IDE --to-epic specs/EPIC_001_APP
python3 cns/epic.py checkpoint --epic specs/EPIC_001_APP
```

[↑ Back to Top](#table-of-contents)

---

## Templates, Blueprints & Owner Inbox

```sh
# Browse and apply built-in card templates (crucible, formal-verify, cold-eye-align, visual-qa, ...)
python3 cns/epic.py template list
python3 cns/epic.py new S2-01 --epic specs/EPIC_001_APP --template crucible --var topic="Auth Redesign"

# Browse and stamp atomic multi-card loop blueprints (19 engineering + 5 vertical starter loops)
python3 cns/epic.py blueprint list
python3 cns/epic.py blueprint list --category vertical
python3 cns/epic.py blueprint apply hardened-epic --epic specs/EPIC_001_APP --var feature="Billing API"
python3 cns/epic.py blueprint apply solo-founder --epic specs/EPIC_001_OPS --apply-streams --enable-personas --dry-run
python3 cns/epic.py blueprint apply product-onramp --epic specs/EPIC_001_APP --var product="Billing API"
python3 cns/epic.py blueprint apply dialectical-panel --epic specs/EPIC_001_APP --var topic="Architecture Review"

# Opt into composable workflows, named agent teams, dialectical panels with human seats, bounded loops & $0 methodology recommendations
python3 cns/epic.py teams list
python3 cns/epic.py workflow list
python3 cns/epic.py workflow plan research-to-spec --var topic="Architecture Review"
python3 cns/epic.py panel formats --json
python3 cns/epic.py methodology list --json
python3 cns/epic.py methodology recommend "stalled after 2 rewinds" --json
python3 cns/epic.py loop evaluate S1-03 --epic specs/EPIC_001_APP --passed --reason "Rubric >= 0.85"

# Queue, triage, or acknowledge human directives & external intake (_cns/OWNER_INBOX.md + Stream #1 Inbox)
python3 cns/epic.py inbox list --epic specs/EPIC_001_APP
python3 cns/epic.py inbox add --epic specs/EPIC_001_APP --author owner --message "Ship billing migration before dark mode"
python3 cns/epic.py inbox ack INBOX-001 --epic specs/EPIC_001_APP --by antigravity-1
python3 cns/epic.py intake add --source-channel email_gmail --title "Urgent billing fix" --body "..."
python3 cns/epic.py intake sync-email --dry-run --stdin
python3 cns/epic.py intake routes --json
python3 cns/epic.py intake render-worker --domain example.com
python3 cns/epic.py board watch --agent coordinator --wake-on-message --watch-inbox --inbox-poll-seconds 60
```

[↑ Back to Top](#table-of-contents)

---

## Metaswarm Board, Chains, Follow-Ons, Reservations, Pause / Resume & Crash Recovery

```sh
# Single-orchestrator background swarm chains (dry-run plan, SHA-256 approve, sidecar setup, tick, status, cancel)
python3 cns/epic.py chain plan --file examples/chains/two-wave-demo.json --json
python3 cns/epic.py chain approve chain-two-wave --confirm-sha 01234567 --json
python3 cns/epic.py chain setup --dry-run --json
python3 cns/epic.py chain tick --all --json
python3 cns/epic.py chain start chain-two-wave --json
python3 cns/epic.py chain status --json
python3 cns/epic.py chain cancel chain-two-wave --reason "Owner halt" --json

# Durable structured follow-on ledger (.cns-board/followons.json)
python3 cns/epic.py followon add --kind implied --title "Add integration test" --source-chain chain-two-wave --json
python3 cns/epic.py followon list --status open --json
python3 cns/epic.py followon summary --json
python3 cns/epic.py followon resolve FO-20261214-001 --action done --resolution "Fixed" --json
python3 cns/epic.py followon promote FO-20261214-001 --epic specs/EPIC_001_APP --json
python3 cns/epic.py followon defer FO-20261214-001 --reason "Post-release"
python3 cns/epic.py followon drop FO-20261214-001 --reason "Duplicate"

# Check live presence, read/tail/search board threads, and post cross-IDE or direct-to-epic messages
python3 cns/epic.py board status
python3 cns/epic.py board presence
python3 cns/epic.py board read --limit 20
python3 cns/epic.py board read --no-sync --limit 20
cns board tail
cns board tail --for laptop-2 --limit 20
cns board tail --no-sync
python3 cns/epic.py board search "schema"
python3 cns/epic.py board post --from antigravity-1 --to @claude-code-1 --kind question --card S1-02 --message "Ready for S2?"
python3 cns/epic.py board post --from program-lead --role program-lead --to-epic EPIC_001_APP --kind directive --priority high --message "Prioritize auth fix"
python3 cns/epic.py board watch --agent program-lead --wake-on-message --timeout 300
python3 cns/epic.py wait-card S1-01 --epic specs/EPIC_001_APP --timeout 120

# Atomically reserve not-yet-created epic numbers, card IDs, or file paths
python3 cns/epic.py board reserve epic --agent antigravity-coord
python3 cns/epic.py board reserve path src/api/auth.py --agent antigravity-coord
python3 cns/epic.py board reservations
python3 cns/epic.py board unreserve path:src/api/auth.py --agent antigravity-coord

# Emergency Pause / Resume, reactive pause wait, non-destructive board archive & Git sync
python3 cns/epic.py board pause --message "Hold for schema review"
python3 cns/epic.py board watch --agent antigravity-1 --timeout 60
python3 cns/epic.py board resume --message "Schema approved"
python3 cns/epic.py board archive --confirm --reason "End of Wave 1"
python3 cns/epic.py board sync

# Inspect stalled locks (read-only), view bounded dirty worktree diffs, or sweep crashed locks (use `doctor --fix-stale-locks` for stale .git/*.lock)
python3 cns/epic.py reclaim --check-stalls --epic specs/EPIC_001_APP
python3 cns/epic.py diff S1-01 --epic specs/EPIC_001_APP
python3 cns/epic.py reclaim --sweep --epic specs/EPIC_001_APP
python3 cns/epic.py sentinel set wave-1 --status READY --ci-green
python3 cns/epic.py sentinel check wave-1
python3 cns/epic.py sentinel clear wave-1
python3 cns/epic.py sentinel sweep --dry-run
python3 cns/epic.py sentinel sweep --json
```

[↑ Back to Top](#table-of-contents)

---

## Ambient Cross-Chat Discovery & Governed OpenAPI 3.x Bridge

Coordinate overlapping concurrent chats without manual setup (`cns ambient`) and inspect or invoke local OpenAPI 3.0/3.1 & Swagger 2.0 specs safely with dry-run-by-default SSRF/auth gates (`cns openapi`):

| Command | Purpose |
| :--- | :--- |
| `cns ambient status` | Inspect active cross-chat sessions, path leases, conflicts, and bounded radar (`--session-id`, `--exclude-private`) |
| `cns ambient heartbeat` | Record or refresh an ambient session heartbeat (`--session-id`, `--agent`, `--tool`, `--paths`, `--branch`) |
| `cns ambient lease` | Acquire a pre-edit ambient path lease (`allow` / `negotiate` / `ask_user` / `hold_wait_user` / `resume_with_decision`) |
| `cns ambient negotiate` | Propose a non-overlapping path split or edit sequence for an active `CONFLICT-*` |
| `cns ambient escalate` | Escalate an unresolvable overlap and deterministically elect exactly one human spokesperson |
| `cns ambient answer` | Resolve an escalated conflict from any chat or Dashboard, unblocking all holding peers simultaneously |
| `cns openapi add` | Register a local OpenAPI 3.x / Swagger 2.0 spec in `cns_openapi.yaml` (`--allowed-hosts`, `--auth-env`) |
| `cns openapi list` | List registered OpenAPI specifications |
| `cns openapi inspect` | Inspect a registered spec and its normalized operations |
| `cns openapi operations` | Search or filter operations in a registered spec (`--query`, `--method`) |
| `cns openapi remove` | Unregister a spec from `cns_openapi.yaml` without deleting files |
| `cns openapi call` | Dry-run preview by default; pass `--execute` (and `--human-approved` for mutations/deletes) to send |

```sh
# Ambient Cross-Chat Discovery, pre-edit path leases, single-spokesperson escalation & Answer-Anywhere resolution
python3 cns/epic.py ambient status --json
python3 cns/epic.py ambient heartbeat --session-id sess-1 --agent antigravity-1 --tool antigravity --paths src/auth/login.py --json
python3 cns/epic.py ambient lease --session-id sess-1 --agent antigravity-1 --paths src/auth/login.py --json
python3 cns/epic.py ambient negotiate CONFLICT-01 --session-id sess-1 --agent antigravity-1 --proposal "Keep login.py; peer takes session.py" --resolved-paths src/auth/login.py --json
python3 cns/epic.py ambient escalate CONFLICT-01 --session-id sess-1 --agent antigravity-1 --question "Who owns login.py first?" --json
python3 cns/epic.py ambient answer CONFLICT-01 --answer "sess-1 edits login.py first" --answered-by owner --json

# Governed OpenAPI 3.x / Swagger 2.0 Tool Bridge (dry-run by default; env-var auth only)
python3 cns/epic.py openapi add billing specs/openapi/billing.yaml --allowed-hosts api.example.com --auth-scheme bearer --auth-env BILLING_API_TOKEN --json
python3 cns/epic.py openapi list --json
python3 cns/epic.py openapi inspect billing --json
python3 cns/epic.py openapi operations billing --method GET --json
python3 cns/epic.py openapi call billing listInvoices --query-params '{"limit": 10}' --json
python3 cns/epic.py openapi call billing listInvoices --query-params '{"limit": 10}' --execute --json
python3 cns/epic.py openapi remove billing --json

# Loopback credential-isolated OpenAPI/tool gateway (keeps secrets inside 0o600 .cns-local/vault/)
cns openapi proxy --bind 127.0.0.1 --port 8769 --allow-host api.example.com
```

### Mission Lenses, Blind Review, Action Policy, A2A & Multi-Lab Composition (`v2.13.0`)

```sh
# Mission Lenses & Solution Frontier (status, custom JSONL emit, public Hub export)
cns frontier status --gaps
cns frontier emit --lens solver-search --node "cand:1" --state testing --domain custom --mark claim --title "Heuristic A"
cns frontier export --format hub-lens --output public-lens.json

# Blind review packets, cross-vendor round-trip checks & default-deny action approvals
cns review-packet S1-01 --epic specs/EPIC_001_APP --blind --json
cns verify-roundtrip --subject-id "lean:Main.thm" --source-file src.lean --intermediate-file mid.md --backtranslated-file back.lean --translator-model model-a --checker-model model-b --json
cns release S1-01 --agent worker-1 --status done --blind-review --epic specs/EPIC_001_APP
cns approve-action --list
cns approve-action <REQUEST_ID> --ttl 300 --reason "Verified target"
cns approve-action <REQUEST_ID> --deny --reason "Rejected"

# Volunteer subscription cap & workspace isolation probe
cns lane-check --share 25 --json

# Loopback-first A2A JSON-RPC bridge & 0o600 bearer tokens
cns a2a serve --host 127.0.0.1 --port 8770 --profile readonly
cns a2a card --profile readonly
cns a2a token create --label partner-agent --profile readonly --scope public
cns a2a token list
cns a2a token revoke --label partner-agent

# 4-step cross-lab model composition, per-step FinOps & observational memory consolidation
cns models --compose --scope public --json
cns models preset list
cns models preset apply <preset-name>
cns usage leaderboard --since-days 7 --by-step-class
cns recall --consolidate --dry-run --json
cns recall --consolidate --after-days 14 --scope public --json
```

### Adaptive Orchestration, IDE MCP Setup, Epic Split, Pod Failover & Encrypted Replica Sync (`v2.14.0`)

```sh
# 1-command non-destructive IDE MCP wiring (default --dry-run; supports primitives 7-tool profile)
cns mcp setup --ide all --profile primitives --dry-run
cns mcp setup --ide all --profile primitives --apply

# Prompt-bloat linters (RL-12a/b/c + skill active body budget) & unified pre-ship gate
cns check-rules --audit-bloat --include-shipped --strict
cns skills context-bill --audit-bloat --strict
cns ship-check --strict --audit-bloat

# Safe multi-mount epic splitting (dry-run by default; zero deletions)
cns epic split EPIC_001_APP --into 2 --target-mounts pod-1 pod-2 --dry-run
cns epic split EPIC_001_APP --into 2 --target-mounts pod-1 pod-2 --apply

# Cloud pod incremental/SIGTERM-eviction checkpointing & 4-phase zero-loss failover
cns pod checkpoint pod-1 --carrier /path/to/carrier.git --scope public --evict
cns pod recover pod-1 --to-pod pod-2 --carrier /path/to/carrier.git --dry-run
cns pod recover pod-1 --to-pod pod-2 --carrier /path/to/carrier.git --apply

# Client-side encrypted S3/R2 off-host replica sync & non-destructive restore
cns replica status --json
cns replica sync --bundle-out ./backup.cnsrep --cipher stdlib-aead --dry-run
cns replica sync --target s3://my-bucket/cns-backups --endpoint https://account.r2.cloudflarestorage.com --cipher stdlib-aead --include-local-checkpoints
cns replica restore --from ./backup.cnsrep --target-dir ./restored-repo --restore-local-checkpoints

# Zero-Back-Edge Shared Cortex pull queries & epistemic falsification invalidation
cns cortex query changed-since --since-seq 0 --scope public --json
cns cortex query who-owns --target symbol:solve_main --scope public --json
cns cortex query cold-scopes --idle-seconds 300 --scope public --json
cns cortex invalidate DEAD-001 --actor verifier-1 --overturn-rank 3 --reason "Counter-proof verified" --receipt-sha sha256:...

# $0.00 adaptive Sim-Lab (6 scenarios incl. Lean 4 proof campaign) & 10,000-agent adaptive scale sim
cns sim-lab --suite adaptive --json
cns sim-scale --tier c --adaptive --chaos --json
```

### Micro-Swarms, Declarative Topologies & Inference Replica Pool

```sh
# Validate, inspect, and preview declarative per-role communication topologies
cns topology check --json
cns topology status --json
cns topology plan --preset peer_to_peer_groups --json

# Pair a structured deliberation panel with a matching topology preset
cns panel plan --topic "Cache eviction strategy" --format formal_debate --topology debate --json

# Inspect and offline-check sticky self-hosted LLM inference replicas (separate from cns replica S3/R2 backups)
cns models pool status --json
cns models pool check --json

# Inspect recent sanitized micro-swarm bursts and run a $0 dry-run (default) or opted-in --execute burst
cns micro-swarm status --json
cns micro-swarm run --primitive triage --items-file items.json --json
cns micro-swarm run --primitive screen --items-file items.json --max-concurrency 8 --max-usd-per-burst 0.50 --execute --json
```

[↑ Back to Top](#table-of-contents)

---

## Health Checks, Validation, Rule Linting & Upgrades

```sh
# Post-Upgrade Doctor (`DOC-01`..`DOC-25`, read-only by default; opt-in --fix / --fix-gitignore / --clean-junk / --fix-stale-locks / --fix-legacy-paths / --ack), non-destructive Shipped GC, and opt-in Self-Housekeeping
python3 cns/epic.py doctor
python3 cns/epic.py doctor --fix
python3 cns/epic.py doctor --fix-gitignore --clean-junk --fix-stale-locks
python3 cns/epic.py doctor --fix-legacy-paths
python3 cns/epic.py doctor --ack
python3 cns/epic.py gc --shipped --dry-run
python3 cns/epic.py housekeep --dry-run

# Progressive Scale & Workload Advisor hints (silent below thresholds) & Unread-HOLD ship-check barrier (exit 12)
python3 cns/epic.py hints list --json
python3 cns/epic.py ship-check --strict --audit-bloat

# Reactive kqueue/inotify board watch with optional shell=False hook (untrusted events refused by default)
python3 cns/epic.py board watch --wake-on-message --on-message /path/to/handler

# Safe Legacy EOS -> SwarmCNS Layout Migration (dry-run by default; requires positive EPIC.md, protects archive/evidence/snapshots/custody, runs legacy schema preflight + post-migration equivalence verification)
python3 cns/epic.py migrate --dry-run
python3 cns/epic.py migrate --apply
python3 cns/epic.py migrate --apply --active-only --exclude "specs/LEGACY_*"
python3 cns/epic.py migrate --apply --epic specs/EPIC_001_APP --include-archived --allow-legacy-plugins

# Release Playbook automation (when modules/releases is installed)
python3 cns/epic.py rel init-playbook --profile standard --json
python3 cns/epic.py rel gate-check REL-01 --epic specs/EPIC_001_REL

# Policy Studio, Layer 0.5 AI Constitution, Blocking Decisions, Knowledge Factory, Wait-Human & Reversible Archive
python3 cns/epic.py mandate templates --json
python3 cns/epic.py mandate constitution --json
python3 cns/epic.py decide list --status pending --json
python3 cns/epic.py knowledge check --epic specs/EPIC_001_APP --json
python3 cns/epic.py wait-human S1-01 --epic specs/EPIC_001_APP --kind external_access --reason "Need staging API key"
python3 cns/epic.py archive S1-05 --epic specs/EPIC_001_APP --actor owner --reason "Deferred"

# Destructive-command guard, edit freeze, skill context-bill & cross-platform background services
python3 cns/epic.py guard check-cmd "pytest -q" --json
python3 cns/epic.py guard freeze src/ --reason "Focused fix"
python3 cns/epic.py guard unfreeze
python3 cns/epic.py skills context-bill --json
python3 cns/epic.py service render --json

# Strict epic validation, PR Proof Gate, opt-in Plan/QA gates, receipts, evidence freshness, backlog reconciliation, privacy checks, dependency hygiene, opt-in Upstream Drift Radar & rule linter
python3 cns/epic.py validate --strict --epic specs/EPIC_001_APP
python3 cns/epic.py check-pr --strict
python3 cns/epic.py plan-gate status S1-01 --epic specs/EPIC_001_APP
python3 cns/epic.py qa-gate status S1-01 --epic specs/EPIC_001_APP
python3 cns/epic.py deps list
python3 cns/epic.py deps check --scan-imports
python3 cns/epic.py upstream init --dry-run
python3 cns/epic.py upstream init --write
python3 cns/epic.py upstream check --dry-run --json
python3 cns/epic.py upstream check --card --json
python3 cns/epic.py upstream status --exclude-private --json
python3 cns/epic.py upstream ack external-cli --version 1.5.0 --by human --json
python3 cns/epic.py upstream sweep --mode report_only --card --json
python3 cns/epic.py digest --weekly --days 7
python3 cns/epic.py digest --strategy --days 7 --max-lines 120 --max-tokens 1500
python3 cns/epic.py verify S1-01 --epic specs/EPIC_001_APP --holdout -- pytest -q
python3 cns/epic.py sim-lab --json
python3 cns/cns_sim.py --suite extended --json
python3 cns/epic.py stale --strict --check-backlog
python3 cns/epic.py stale --backfill
python3 cns/epic.py check-privacy --strict
python3 cns/epic.py privacy posture --json
python3 cns/epic.py audit-public --strict --json
python3 cns/epic.py privacy install-hook --pre-commit --pre-push
python3 cns/epic.py new --private --auto-id --title "Capture note" --scope "Draft" --acceptance "Reviewed" --json
python3 cns/epic.py backlog hygiene --json
python3 cns/epic.py bulk --all-epics --json
python3 cns/epic.py personas catalog --json
python3 cns/epic.py snapshot api-rates --epic specs/EPIC_001_APP --from-file /tmp/rates.json --format json --card S1-01
python3 cns/epic.py check-rules --strict

# 10-second repo onboarding, install/upgrade, or refresh your global trusted CLI (~/.cns/trusted/)
python3 cns/epic.py init --dry-run
python3 /path/to/swarmcns/scripts/install.py --destination /path/to/your-repo
python3 /path/to/swarmcns/scripts/install.py --destination /path/to/your-repo --upgrade
python3 /path/to/swarmcns/scripts/install_global.py --upgrade
```

[↑ Back to Top](#table-of-contents)

---

## Privacy Hooks, Git Blob Scans & Public Audits

The privacy hooks stop private cards, private-stream files, and secrets from reaching Git. The pre-commit hook scans what is actually staged, not just your working copy. The pre-push hook scans every commit you are about to push, so a leak removed by a later commit is still caught.

```sh
# Install (or refresh) the pre-commit and pre-push privacy hooks
python3 cns/epic.py privacy install-hook --pre-commit --pre-push

# What the pre-commit hook runs: worktree checks plus the staged Git index blobs
python3 cns/epic.py check-privacy --strict --staged-blobs

# Replace private IDs and paths in findings with private-ref:<sha8> tokens (automatic when CI=true)
python3 cns/epic.py check-privacy --strict --redact-findings

# Offline public-flip audit; fails on shallow, partial, or truncated history scans
python3 cns/epic.py audit-public --strict --json

# Accept a truncated history scan on purpose (stays P2, prints a loud override banner)
python3 cns/epic.py audit-public --strict --allow-truncated-history
```

| Flag | Command | What it does |
|---|---|---|
| `--staged-blobs` | `check-privacy` | Scans the blobs in the Git index, so partial staging or a cleaned worktree cannot hide a leak. |
| `--pushed-refs-stdin` | `check-privacy` | Reads pre-push ref lines from stdin and scans every new blob **and every introduced path** in each pushed range. |
| `--pushed-fallback-head` | `check-privacy` | With `--pushed-refs-stdin`: if stdin is empty (an earlier hook line consumed it), scans `HEAD` minus the remote's branches instead of skipping. |
| `--remote <name>` | `check-privacy` | Target remote; already-public content on that remote's branches is never re-scanned. |
| `--redact-findings` | `check-privacy` | Pseudonymous `private-ref:<sha8>` tokens instead of raw private IDs or paths. On by default when `CI=true`. |
| `--allow-truncated-history` | `audit-public` | Downgrades a shallow/partial clone, failed history walk, or truncated scan from a `--strict` P1 blocker to P2. |

**Guarantees and limits:**

- **Hooks share stdin:** the pre-push hook saves the ref list to a temp file and restores it, so later lines such as `git lfs pre-push` still work.
- **Older CLIs degrade loudly:** if a vendored CLI predates the blob-scan flags, the hook runs the basic check and prints a warning instead of failing with a usage error.
- **Structured files:** JSONC comments, trailing commas, custom YAML tags (`!Ref`, `!!python/name:`), and empty files parse cleanly. Helm templates get a non-blocking note. Any file that still cannot be parsed fails closed under `--strict`, and always fails if it lexically contains private-department or private-email markers.
- **Tokens are pseudonymous, not secret:** `private-ref:<sha8>` is a stable unkeyed hash, so short guessable IDs can be recovered by brute force.
- **Audit full history in CI:** `audit-public --strict` reports `SHALLOW_CLONE_HISTORY`, `PARTIAL_CLONE_HISTORY`, `HISTORY_ENUMERATION_FAILED`, `GIT_LOG_FAILED`, `COMMIT_LOG_TRUNCATED`, or `UNSCANNED_HISTORY_BLOBS` as P1 when it could not read every commit. Check out full history first (for example `fetch-depth: 0` in `actions/checkout`).

[↑ Back to Top](#table-of-contents)

---

## Zero-Trust Security, Device Budgets, Sandbox & Team Governance

```sh
# Verify any external repo from your read-only Global Trusted CLI BEFORE opening it in an AI IDE
~/.cns/bin/cns verify-repo --strict --repo /path/to/external-repo

# Inspect trust policy, pin legitimate local .git/hooks/* by SHA-256, device hardware profile, live Terminal Control Room, FinOps leaderboard & ingestion, and Docker sandbox
~/.cns/bin/cns trust status --repo /path/to/external-repo
~/.cns/bin/cns trust approve-hook pre-commit --repo /path/to/your-repo
~/.cns/bin/cns trust approve-hook --all --repo /path/to/your-repo
~/.cns/bin/cns trust revoke-hook pre-commit --repo /path/to/your-repo
~/.cns/bin/cns device detect
python3 cns/epic.py top --once --json
python3 cns/epic.py top --portfolio --once --plain
~/.cns/bin/cns usage show --repo /path/to/your-repo
~/.cns/bin/cns usage show --card S1-01 --repo /path/to/your-repo
python3 cns/epic.py usage ingest --tool all --since 48 --dry-run
python3 cns/epic.py usage otlp-listen --host 127.0.0.1 --port 4318 --json-status
python3 cns/epic.py usage leaderboard --since-days 7
python3 cns/epic.py usage leaderboard --billing-mode subscription
python3 cns/epic.py usage leaderboard --share-card
python3 cns/epic.py usage leaderboard --json
python3 cns/epic.py bakeoff compare ../wt-a ../wt-b --card S1-01 --epic specs/EPIC_001_APP
~/.cns/bin/cns sandbox status --repo /path/to/external-repo
~/.cns/bin/cns sandbox reviewer --dry-run --repo /path/to/external-repo

# Optional remote Git CAS leases (disabled by default; enable via leases.remote_enabled: true)
python3 cns/epic.py lease status S1-01 --epic specs/EPIC_001_APP

# Multi-user invites, contributor applications, and member management
python3 cns/epic.py team invite --github bob --handle bob --role member
python3 cns/epic.py team applications
python3 cns/epic.py team kick bob --reason "Rotating access"
```

[↑ Back to Top](#table-of-contents)

---

## Native MCP Server, Master Orchestrator & Optional Modules

```sh
# Print least-privilege MCP config for Claude, Antigravity, Cursor, Devin, OpenCode, Cline, Roo Code, OpenClaw, or VS Code, or serve stdio
~/.cns/bin/cns mcp config --repo /path/to/your-repo --profile cos --client antigravity
~/.cns/bin/cns mcp config --repo /path/to/your-repo --profile cos --client devin
~/.cns/bin/cns mcp config --repo /path/to/your-repo --profile cos --client opencode
~/.cns/bin/cns mcp serve --repo /path/to/your-repo --profile cos
~/.cns/bin/cns mcp serve --repo /path/to/your-repo --transport http --host 127.0.0.1 --port 8768 --profile owner_readonly

# Master Orchestrator outer loop (status, policy ceiling, watchdog tick, adjudication, Skeptic QA)
python3 cns/epic.py orchestrator status
python3 cns/epic.py orchestrator policy
python3 cns/epic.py orchestrator tick --json
python3 cns/epic.py orchestrator skeptic --solo --json

# Optional modules (when enabled via --with-module), Autopilot/Reflex/Skills/ACP, signed webhooks, IDE plugins & UI highlight decks
python3 cns/epic.py autopilot status --json
python3 cns/epic.py autopilot report --since 24h --history 10 --json
python3 cns/epic.py autopilot unquarantine --all --json
python3 cns/epic.py autopilot budget --json
python3 cns/epic.py reflex eval --dry-run --json
python3 cns/epic.py skills list --json
python3 cns/epic.py skills catalog list --json
python3 cns/epic.py models status --json
python3 cns/epic.py personas list --json
python3 cns/epic.py kill-switch status --json
python3 cns/epic.py acp serve --mode readonly --exclude-private
python3 cns/epic.py dispatch --epic specs/EPIC_001_APP --dry-run --json
python3 cns/epic.py notify status
python3 cns/epic.py notify test --dry-run
python3 cns/epic.py gh format-pr-comment --epic specs/EPIC_001_APP --cards S1-01
python3 cns/epic.py gh work-issue 42 --epic specs/EPIC_001_APP --issue-json issue.json --fork --dry-run
python3 cns/epic.py gh check-pr --strict
python3 cns/epic.py sync plan --provider jira --epic specs/EPIC_001_APP --from-file jira-working-set.json
python3 cns/epic.py sync plan --provider sentry --epic specs/EPIC_001_APP --from-file sentry-events.json
python3 cns/epic.py sync export-status --provider jira --epic specs/EPIC_001_APP
python3 /path/to/swarmcns/scripts/install_plugin.py --target antigravity --dry-run
python3 cns/epic.py lean status --epic specs/EPIC_001_LEN
python3 cns/epic.py exp leaderboard --epic specs/EPIC_001_EXP
python3 cns/epic.py rel gate-check REL-01 --epic specs/EPIC_001_REL
python3 cns/epic.py ops due --days 14
python3 cns/epic.py showcase build --epic specs/EPIC_001_APP --images-dir docs/images
```

[↑ Back to Top](#table-of-contents)

---

## Storage Substrate SPI, `cns resolve` & Tri-State Scope Flags

Resolve exported `source_id` provenance stamps for freshness across Git (`git_plain`, `companion_git`) and non-Git (`sqlite_local` `rev-<n>`) mounts with graceful `non_git_mount` fail-closed handling, and constrain validation/search/recall to explicit scopes ([Storage-Agnostic Substrate SPI Handbook](handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md)):

```sh
# Check freshness of an exported source_id stamp (current | stale | superseded | locked | unknown)
cns resolve <source_id> --mount default --scopes public --json

# Constrain recall or indexed card search strictly to visible scopes (never widens clearance)
cns recall "auth" --scopes public,repo_private --limit 8
cns find --scopes public --since 7d --json

# Tri-state read-evaluation gates (0=PASS | 1=FAIL | 2=ERROR | 3=INCOMPLETE; precedence 2 > 1 > 3 > 0)
cns validate --strict --epic specs/EPIC_001_APP --scopes public --json
cns check-pr --strict --scopes public --allow-incomplete-scopes
cns preflight --scopes public --json

# Safe 4-phase authoritative mount relocation (dry-run by default; pass --archive-source for reversible archive)
cns storage relocate EPIC_001_APP --to-mount archive-mount --dry-run
cns storage relocate EPIC_001_APP --to-mount archive-mount --apply --archive-source
```

| Flag | Commands | Behavior |
| :--- | :--- | :--- |
| `--mount <id>` | `resolve` | Target storage mount ID (default: `default`). |
| `--scopes <s1,s2>` | `resolve`, `recall`, `find`, `validate`, `check-pr`, `preflight` | Comma-separated `ScopeId` filter intersected with caller clearance (never widens). |
| `--allow-incomplete-scopes` | `validate`, `check-pr`, `preflight` | Permit exit code `3` (`INCOMPLETE`) in partial-clearance CI jobs; still fails closed on `1` (`FAIL`) or `2` (`ERROR`/`POLICY_BLOCK`). |
| `--include-locked-artifact-count` | `validate`, `check-pr`, `preflight` | Opt in to exact `Coverage.locked_skipped_artifacts` count for local admin/debug inspection (defaults to `None` to prevent cardinality side channels). |

*(Note: `cns preflight` keeps `2 = POLICY_BLOCK` for backwards compatibility and adds `3 = INCOMPLETE`. `cns_plan_gate.py` exit codes `3/4/5` are unchanged.)*

[↑ Back to Top](#table-of-contents)

---

## Universal Cloud & Remote Agents (`cns cloud`, `cns mcp token`, `cns brief --cloud`)

Configure copy-paste Mode A (air-gapped Git-native) and Mode B (live remote Streamable-HTTP MCP) adapters across all 7 cloud coding platforms — Google Antigravity Remote Agents, Anthropic Claude Code Cloud, OpenAI Codex Cloud, Cursor Cloud Agents, GitHub Copilot Coding Agent, Cognition Devin, and OpenHands Cloud ([Cloud Workers & Sandboxes Handbook](handbooks/CLOUD_WORKERS_AND_SANDBOX_HANDBOOK.md)):

```sh
# 1. Preview, initialize, inspect, and verify cloud adapters (7 platforms or 'all')
cns cloud init --providers all --mode auto --dry-run
cns cloud init --providers all --mode auto
cns cloud status
cns cloud verify

# 2. Mint, inspect (metadata only), and revoke scoped Mode B HTTP MCP tokens (4h TTL default, 24h max)
cns mcp token create --label cloud-worker --profile cloud_worker --ttl 4h --scopes public --bind-epic EPIC_001_APP --bind-card S1-01
cns mcp token list
cns mcp token revoke --label cloud-worker

# 3. Generate a PRIV-06-safe self-contained cloud task brief (opt-in --acquire-lease acquires CAS lease pre-dispatch)
cns brief S1-01 --epic specs/EPIC_001_APP --cloud --provider codex --acquire-lease

# 4. Verify cloud PRs against remote CAS fencing tokens (rejects stale zombie VMs)
cns check-pr --strict --verify-remote-lease

# 5. Run the permanent $0 cloud simulation suite
cns sim-lab --suite cloud --json
```

*(Repo-tracked MCP config files are emitted only when you explicitly pass `--write-repo-mcp --mcp-url https://...` and contain strictly env-var placeholders — never raw tokens. Run `cns doctor` to verify `DOC-24` secret hygiene across all 18 cloud/MCP config paths.)*

[↑ Back to Top](#table-of-contents)

---

## Hyperscale Scaling, Shared Cortex, Merge Trains & Simulation

Opt into Tier-1 `git_indexed` storage (keeping plain Markdown as source of truth), generate bounded `$0` digests, share verified facts across pods, land branches via speculative `O(log B)` merge trains, and run deterministic `$0.00` scale simulations ([Hyperscale Swarms & Self-Hosting Scaling Handbook](handbooks/HYPERSCALE_SWARMS_HANDBOOK.md)):

```sh
# 1. Inspect scale status, enable Tier-1 3-DB WAL index, rebuild, or revert cleanly to git_plain
cns scale status --json
cns scale enable --tier git_indexed --fsync-mode checkpoint
cns index rebuild --json
cns scale export-plain --revert-mode

# 2. Generate deterministic $0 PRIV-06-partitioned board digests
cns board digest --squad backend --tier squad --format md
cns board digest --tier program --budget-tokens 24000 --format json

# 3. Publish facts, take semantic leases/races, and recall context (<10 ms, <= 4k tokens)
cns cortex publish PROVED symbol:auth.verify_token --summary "Signature expiry proved" --receipt-sha abc123 --export-ref
cns cortex list --kind PROVED --limit 25 --json
cns cortex lease symbol:auth.verify_token --holder worker-01 --card S1-01 --ttl 1800
cns cortex race subgoal:fast_solver --k 3 --approach spectral --holder worker-02
cns cortex recall "auth token expiry" --max-tokens 4000 --json

# 4. Enqueue, run, inspect, and CAS-control speculative merge trains
cns merge-train enqueue cns/work/s1/S1-01-e1 --tier main --card S1-01 --agent worker-01 --receipt-sha abc123
cns merge-train run --tier main --target-ref refs/heads/main --max-batch-size 16 --json
cns merge-train status --tier main --json
cns merge-train control pause --tier main --expected-epoch 0 --actor lead --reason "Investigating flaky test"

# 5. Run $0.00 3-tier scale simulation (100 / 1,000 / 10,000 agents) with chaos fuzzing
cns sim-scale --tier all --seed 42 --chaos --out-json sim_scale.json --out-md sim_scale.md
cns sim-scale --tier c --agents 10000 --seed 42 --json

# 6. Plan, bootstrap, inspect, drain/collapse & rebalance Tier-2 multi-pod topologies
cns pod plan --agents 2500 --json
cns pod bootstrap --agents 2500 --dry-run
cns pod bootstrap --agents 2500 --apply
cns pod doctor
cns pod drain pod-2 --to-pod pod-1 --apply
cns pod drain pod-1 --to-pod default --apply
cns pod rebalance --agents 2500 --apply
```

[↑ Back to Top](#table-of-contents)

---

## Portable Single-Namespace Kubernetes Deployment (`cns deploy`)

Offline, zero-network Kubernetes installer and pluggable `DeployTarget` SPI dispatcher backed by the 256-state `evaluate_k8s_deploy_gate()` (`K8sDeployGateMatrix.lean` `#129`, `CnsK8sSecretBootstrapLock.tla` `#30`, `$0` Sim-Lab `--suite k8s` `#32`) and the 64-state `evaluate_deploy_target_gate()` (`DeployTargetGateMatrix.lean` `#132`, `$0` Sim-Lab `--suite deploy_spi` `#35`). Guides: [Portable Single-Namespace Kubernetes Deployment Handbook](handbooks/KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md) and [Pluggable DeployTarget SPI](DEPLOY_TARGET_SPI.md).

| Command | Purpose |
| :--- | :--- |
| `cns deploy k8s [--namespace <ns>] [--postgres-mode bundled\|external] [--postgres-sslmode require\|verify-ca\|verify-full] [--external-postgres-url <url>] [--image-registry <reg>] [--image-tag <tag>] [--storage-class <sc>] [--secrets-mode k8s-secret\|external-secrets] [--secret-name <name>] [--create-namespace] [--replicas <n>] [--release-name <rel>] [--format manifests\|values] [--output/-o <path>] [--audit] [--json]` | Render standalone multi-document K8s YAML or Helm `values.yaml` override offline with optional inline security gate audit |
| `cns deploy init-secrets [--repo-root <path>] [--namespace <ns>] [--mode k8s-secret\|external-secrets] [--output/-o <path>] [--postgres-mode bundled\|external] [--external-postgres-url <url>] [--secret-name <name>] [--token-label <label>] [--token-profile <profile>] [--allowed-scopes <csv>] [--rotate] [--json]` | Atomically generate `0o600` K8s `Secret` YAML (strictly outside tracked Git dirs, default `.cns-local/k8s-secrets/<ns>/secrets.yaml`) or secret-free `ExternalSecret` template under exclusive lock + monotonic `bootstrap_epoch` |
| `cns deploy validate --file/-f <path\|-> [--namespace <ns>] [--postgres-mode bundled\|external] [--json]` | Audit rendered multi-document K8s YAML against all 8 VP-Engineering invariants and print verdict + structured findings |
| `cns deploy targets [--no-entry-points] [--json]` | List built-in (`k8s`) and discovered `swarmcns.deploy_targets` entry-point adapters with capabilities, egress policy, and secret isolation mode |
| `cns deploy run --target <name> [--op validate\|provision\|status\|teardown] [--spec <path\|->] [--posture <p>] [--target-is-public] [--contains-private-data] [--allow-scoped-https] [--allow-unrestricted-egress] [--allow-llm-https-egress] [--namespace <ns>] [--output/-o <path>] [--audit] [--no-entry-points] [--json]` | Dispatch a lifecycle operation on any registered `DeployTarget` behind the fail-closed 64-state PRIV-06/egress/secret gate (exit `2` on denial) |

```sh
# 1. Bootstrap out-of-band secrets (0600, outside tracked Git dirs)
cns deploy init-secrets --namespace swarmcns --mode k8s-secret

# 2. Render standalone manifests offline and run the 8-check security gate
cns deploy k8s --namespace swarmcns --postgres-mode bundled --format manifests --output swarmcns.yaml --audit

# 3. Validate Helm-rendered YAML in CI before applying
helm template swarmcns deploy/charts/swarmcns --namespace swarmcns | cns deploy validate --file - --namespace swarmcns --postgres-mode bundled

# 4. List pluggable deploy targets and run the built-in k8s adapter via the SPI
cns deploy targets
cns deploy run --target k8s --op validate --namespace swarmcns
```

[↑ Back to Top](#table-of-contents)

---

## Multi-Repo Self-Org, Session Title, Modular Rules, Hooks & Attention (`v2.19.0`)

| Command | Purpose |
| :--- | :--- |
| `cns portfolio presence [--json]` | Read-only `PRIV-06`-safe cooperative peer presence across `~/.cns/portfolio.yaml` |
| `cns portfolio forget <slug>` | Remove a repository slug or path from `~/.cns/portfolio.yaml` |
| `cns portfolio coordinator register|unregister|status` | Manage neutral pluggable fleet coordinators in `0o600` `~/.cns/fleet_owners.json` (disjoint scopes) |
| `cns ambient route-check [--target-slug <slug>] [--stage <hint>] [--json]` | Deterministic pre-action routing verdict (`EXECUTE_HERE`, `PROPOSE_BUNDLE_TO_ACTIVE`, `CHAIN_SENTINEL_BEHIND`, `ROUTE_CROSS_REPO`) |
| `cns session title "<title>" [--client auto] [--scope-expand] [--no-prefix] [--json]` | Sanitized, loopback-pinned session title update across 13 IDE/CLI clients + `.cns-board/presence.json` |
| `cns hooks list|validate|test|run [--event <name>] [--dry-run] [--json]` | Manage declarative lifecycle hooks in `cns/cns_hooks.yaml` (6 events; `test` is dry-run by default) |
| `cns attention [--ack <id> | --resolve <id>] [--category <cat>] [--json]` | Inspect or resolve all 5 unified Owner Attention categories (`owner_inbox`, `direct_mentions`, `decisions`, `action_approvals`, `awaiting_owner`) |

[↑ Back to Top](#table-of-contents)

---

## Human `/recap`, Anti-YOLO Decision Briefs & Cross-Session Finder

```sh
# <=20-line 5-section human context recap (Goal, Key Decisions & Settled Battles, Risks, Artifacts, Next Move)
cns recap
cns recap --epic specs/EPIC_001_APP
cns recap --session sess-auth-pub
cns recap --workstream "auth" --full
cns recap --exclude-private --json

# Anti-YOLO blast-radius flags + custom 3rd-option reply on any Owner Attention item
cns attention
cns attention --resolve FO-20270101-002 --action custom --note "Stage keys in vault first, then roll out canary."

# Fast local privacy-partitioned FTS5 cross-session finder (<50ms warm query)
cns find-session "RS256 verifier"
cns recall --sessions "RS256 verifier" --limit 8 --exclude-private
```

[↑ Back to Top](#table-of-contents)

---

## Least-Privilege MCP Profiles & Tool Tiers

Every MCP tool call passes through a Lean 4–verified profile gate ([Chief of Staff MCP Handbook](handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md)):

| Profile | Permitted Tool Tiers | Intended Role |
| :--- | :--- | :--- |
| **`core`** *(cns-mcp default)* | `read` (`8`) + `inbox_write` (`2`) + `cos_write` (`8`) + `execution_claim` (`2`) | Compact default MCP surface (`20` tools via `CORE_PROFILE_TOOLS`: status/ready/read/search/recall/board/validate/verify, `cns_intake_add`/`cns_intake_resolve`, card/bug/comment/card_status/card_archive/inbox/board/checkpoint, and `cns_claim`/`cns_release`; pass `--profile primitives` for `7`, `--profile cos` for `94`, or `--profile full` for `97` tools) |
| **`primitives`** | `4` read + `1` coordination write + `2` execution claim/release (`PRIMITIVES_PROFILE_TOOLS`) | Minimal-context 7-tool coding surface (`cns_overview`, `cns_ready`, `cns_card_read`, `cns_recall_related`, `cns_board_post`, `cns_claim`, `cns_release`) for frontier agents |
| **`cloud_worker`** | `10` read + `4` gitignored coordination/telemetry writes (`CLOUD_WORKER_PROFILE_TOOLS`) | Scoped remote cloud coding agents over HTTP MCP (`14` tools: `cns_overview`, `cns_ready`, `cns_card_read`, `cns_cloud_brief`, `cns_search`, `cns_recall_related`, `cns_board_snapshot`, `cns_validate`, `cns_check_pr_proof`, `cns_preflight_check`, `cns_board_post`, `cns_followon_add`, `cns_usage_record`, `cns_request_human_permission`; zero host worktree mutations, `local_private` unconditionally denied, mandatory TTL `60s..24h`, canonical `--bind-epic`/`--bind-card` auto-revocation) |
| **`readonly`** | `read` (`52` read-tier tools: `cns_overview`, `cns_ready`, `cns_card_read`, `cns_cloud_brief`, `cns_search`, `cns_recall_related`, `cns_resolve_source_id`, `cns_recap`, `cns_attention_summary`, `cns_preflight_check`, `cns_upstream_status`, `cns_frontier_status`, `cns_topology_status`, `cns_micro_swarm_status`, `cns_ambient_status`, `cns_openapi_list`, `cns_chain_status`, `cns_followon_list`, `cns_strategy_digest`, `cns_autopilot_status`, `cns_autopilot_report`, `cns_backlog_hygiene`, `cns_next_batch`, `cns_bulk_preview`, `cns_housekeep_plan`, `cns_reflex_status`, `cns_models_status`, `cns_personas_catalog`, `cns_teams_list`, `cns_workflows_list`, `cns_workflow_plan`, `cns_skills_status`, `cns_skills_catalog_search`, `cns_cross_repo_status`, `cns_mandate_check_change`, `cns_board_snapshot`, `cns_verify_repo`, `cns_trust_status`, `cns_usage_show`, `cns_validate`, `cns_check_rules`, `cns_sentinel_check`, `cns_orchestrator_tick`, `cns_ops_due`, `cns_notify_status`, `cns_get_card_dirty_diff`, `cns_check_pr_proof`, `cns_list_worktrees`, `cns_worktree_status`, `cns_worktree_race_status`, `cns_merge_audit`, `cns_finops_leaderboard`) plus `8` privacy-filtered `cns://` resources | Status dashboards, `<= 20`-line human recap (`cns_recap`), Unified Owner Attention summary (`cns_attention_summary`), Solution Frontier & Gap Ledger inspection (`cns_frontier_status`), declarative topology & denial-audit status (`cns_topology_status`), recent sanitized micro-swarm bursts (`cns_micro_swarm_status`), worktree race & merge-resolution audits (`cns_worktree_race_status`, `cns_merge_audit`), `PRIV-06`-safe cloud brief inspection (`cns_cloud_brief`), exported `source_id` freshness resolution (`cns_resolve_source_id`), two-tier batch/cross-epic preflight coherence (`cns_preflight_check`), offline Upstream Drift Radar inspection (`cns_upstream_status`), unified next-batch triage audit (`cns_next_batch`), background swarm chain inspection (`cns_chain_status`), follow-on ledger (`cns_followon_list`), local strategy digest (`cns_strategy_digest`), ambient cross-chat peer inspection (`cns_ambient_status`), OpenAPI spec discovery (`cns_openapi_list`), one-call Autopilot digests (`cns_autopilot_report`), `O(N)` GraphRAG recall (`cns_recall_related`, incl. `reviewed_only` & provenance weighting), backlog hygiene, bulk & self-housekeeping dry-run previews (`cns_backlog_hygiene`, `cns_bulk_preview`, `cns_housekeep_plan`), personas/teams/workflows inspection, model router inspection, cross-repo status, `L0..L4` policy checks, Autopilot/Reflex/Skills/catalog inspection, PR Proof Readiness, linked worktree inspection, FinOps leaderboard, dirty worktree diff inspection, webhook status, rule/sentinel/orchestrator watchdogs, and read-only audits (`52` tools) |
| **`owner_readonly`** | `read` (same `52` read-tier tools) plus owner-authorized private-stream access & `8` `cns://` resources | Remote personal assistants over hardened loopback HTTP MCP (`cns mcp serve --transport http` with per-token `allowed_scopes` intersection; default `["public"]`) + zero-open-port Cloudflare Tunnel (`52` tools; zero writes) |
| **`inbox_only`** | `inbox_write` (`cns_intake_add`, creator-scoped `cns_intake_resolve`; zero `cns://` resources) | Blind external intake & creator-scoped reply closure (Cloudflare Email Worker, `support@swarmcns.ai` back office, social/community bots, Google Workspace Gemini, webhook relays) — zero repo-read surface (`2` tools) |
| **`cos`** *(plugin preset)* | `read` + `cos_write` + `inbox_write` (`42` orchestration & intake write tools) | Chief of Staff orchestration — Human `/recap` (`cns_recap`), Unified Owner Attention (`cns_attention_summary`), Solution Frontier (`cns_frontier_status`), topology & micro-swarm status (`cns_topology_status`, `cns_micro_swarm_status`), cloud briefs (`cns_cloud_brief`), freshness resolution (`cns_resolve_source_id`), preflight coherence (`cns_preflight_check`), offline Upstream Drift Radar (`cns_upstream_status`), worktree race & merge-resolution audits (`cns_worktree_race_status`, `cns_merge_audit`), single & bounded batch carding (`cns_new_card`, `cns_new_cards_batch`), card status transitions (`cns_card_status`), follow-on creation & triage, blind intake & closure, ambient conflict Answer-Anywhere resolution, governed dry-run/executed OpenAPI calls, quarantined skill proposals, atomic backlog promotion, opt-in `$0` self-housekeeping, worktree GC, archive/rewind/trash, inbox directives, board messages, pause/resume, `<= 5s` kill-switch, policy proposals, `DEC-*` resolution, `wait-human`, `$0` reply drafts, Owner Email-to-CoS, sentinels, conflict adjudication, and Skeptic QA (`94` tools) |
| **`full`** | `read` + `cos_write` + `inbox_write` + `execution_claim` (`cns_claim`, `cns_release`) + `cns_micro_swarm_run` | Execution agents inside an authorized workspace (`97` tools; includes `ActionPolicy`-gated `cns_micro_swarm_run` with dry-run default; MCP `2025-06-18` `ToolAnnotations` with `openWorldHint` + `structuredContent`, typed `effect_class` + `outcome_state`, and all safety, constitutional, and quota gates enforced; denied known tools return `allowed_profiles` on `ProfileDeniedError`) |

- **User-registered & hardened loopback HTTP:** Always register SwarmCNS MCP in your personal client config pointing at `~/.cns/bin/cns` — never auto-run `.mcp.json` from an untrusted repository (`cns doctor` / `cns guard` warn when sibling `.mcp.json` co-mounts root-write `filesystem`/`git` servers alongside `/freeze` or read-only personas). For remote personal assistants and Mode B cloud workers, run `cns mcp serve --transport http` (strict loopback binding + `0o600` SHA-256 bearer tokens + monotonic profile ceiling clamping + `60 req/min` rate limits, tightened to `30 req/min` / `256 KB` body on `cloud_worker`).
- **Human-only constitutional & security escapes stay off-limits:** Destructive trash purges, policy activations, mandate steers, human decision resolutions/rollbacks, Skeptic overrides, external skill admissions, live outbound email/GitHub sends, sandbox opt-outs, quota overrides, dangerous-card approvals, and team kicks are omitted from `tools/list` and unconditionally denied across all `8` profiles (see [Chief of Staff MCP Handbook](handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md)).

[↑ Back to Top](#table-of-contents)
