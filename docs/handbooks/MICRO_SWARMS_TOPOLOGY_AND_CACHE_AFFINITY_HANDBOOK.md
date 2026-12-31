# Micro-Swarms, Communication Topologies & Replica Cache Affinity Handbook

Opt-in guide to running high-concurrency small-model **micro-swarm** bursts, enforcing declarative per-role **communication topologies** with hard send and model budgets, and routing stateful agents to sticky self-hosted inference replicas for KV prefix-cache reuse. Written for both newcomers exploring SwarmCNS beyond single-agent coding and operators scaling self-hosted inference fleets.

## Table of Contents

1. [1. Executive Summary](#1-executive-summary)
2. [2. Real-World Use Cases](#2-real-world-use-cases)
3. [3. Concrete High-Level Worked Example](#3-concrete-high-level-worked-example)
4. [4. Step-by-Step Setup & Implementation Guide](#4-step-by-step-setup--implementation-guide)
5. [5. Full Technical Specification & Reference Details](#5-full-technical-specification--reference-details)
6. [Related Documentation](#related-documentation)

---

## 1. Executive Summary

Full coding agents carry worktrees, shell access, and long reasoning loops — great for implementing features, but slow and expensive for high-volume tasks like screening hypotheses, scoring rubric items, triaging incoming issues, or estimating difficulty across hundreds of candidates. **Micro-swarms** solve this by dispatching compact, schema-validated bursts of small-model calls under strict cost, token, concurrency, and quarantine guardrails.

When many agents collaborate on the same board, an unrestricted chat room quickly becomes noisy and hard to audit. **Declarative communication topologies** replace ad-hoc chatter with a concise YAML policy describing which roles may message which channels, how many sends and characters each role may consume, and which model cost tier each role may call.

Finally, self-hosted inference engines (`vLLM`, `SGLang`, `llama.cpp`, `Ollama`) reuse expensive KV prompt-prefix caches only when repeated prompts with the same system prefix land on the same replica. **Replica prefix-cache affinity** deterministically maps each agent, epic, or subtree to a preferred replica while keeping safe failover and strict egress controls intact.

- **Zero overhead on default solo repositories:** Without a configured topology, replica pool, or opted-in burst, SwarmCNS skips loading these modules, keeps all new Dashboard panels hidden, and makes zero outbound network calls.
- **Dry-run first and `$0` local default:** Micro-swarm runs estimate cost offline until you explicitly pass `--execute` (or `opt_in: true` via the `full` MCP profile) and pass `ActionPolicy` approval.
- **Fail-closed epistemic quarantine:** Every micro-swarm completion is sanitized, scanned, and wrapped in an `<untrusted_micro_swarm>` envelope even in solo mode — it has zero authority to edit cards, claim locks, or issue human directives.
- **No collision with off-host backups:** Repository S3/R2 backup replicas stay under `cns replica`; inference pool routing lives under `cns models pool`.

[↑ Back to Top](#table-of-contents)

---

## 2. Real-World Use Cases

| Team / Role | Trigger | What You Use | Practical Outcome |
| :--- | :--- | :--- | :--- |
| **Research Lead** | Screening 200 candidate hypotheses before launching expensive formal proofs | `cns micro-swarm run` (`screen`) with dry-run estimate first | Filters weak candidates in parallel with strict JSON schemas and a hard USD cap |
| **Maintainer / Triage Bot** | Classifying incoming issues or support notes without letting noisy replies flood the board | `cns micro-swarm run` (`triage`) + `relay` topology | Produces structured, quarantined triage labels with zero autonomous card mutations |
| **Multi-Agent Swarm Coordinator** | Running 4–16 concurrent worker roles across specialist channels | `cns/topology.yaml` (`peer_to_peer_groups` or `hierarchical`) | Enforces host-bound roles, send/character budgets, and model cost caps with sanitized denial audits |
| **Design / Architecture Review Chair** | Running structured multi-round debates without agents talking past one another | `cns panel plan --topology debate` | Maps formal debate and roundtable formats directly to bounded topology presets |
| **Self-Hosted GPU Operator** | Operating 2–64 `vLLM`, `SGLang`, or `llama.cpp` replicas serving shared system prompts | `cns models pool status` & `check` + local `.cns-local/models.json` | Keeps stateful agents sticky to warm KV caches with circuit-breaker failover and FinOps hit-rate tracking |

[↑ Back to Top](#table-of-contents)

---

## 3. Concrete High-Level Worked Example

Imagine a team evaluating 120 incoming feature requests against a quality rubric before committing coding sprints, using two local `vLLM` replicas on loopback ports and a bounded `relay` topology so triage bots can only post structured summaries to reviewers.

1. **Preview the topology offline:** The coordinator validates `cns/topology.yaml` (preset `relay`, `max_sends: 10`, `max_chars: 1200`, `max_cost_tier: zero` for scouts) and confirms zero cycles or forbidden keys.
2. **Verify replica pool safety:** The operator runs `cns models pool check` to confirm both local `vLLM` endpoints pass SSRF IP-pinning, redirect blocking, and private-LAN pin checks without touching any remote server.
3. **Estimate burst cost at `$0`:** Running `cns micro-swarm run` without `--execute` groups all 120 items by shared system prefix and preferred replica, computes token and USD bounds, and exits cleanly with zero network traffic.
4. **Execute an opted-in burst:** After confirming `ActionPolicy` allows the spend class, the operator passes `--execute`. Workers execute in parallel up to per-replica semaphore slots, record prefix-cache hits in FinOps, validate every response against the strict `rubric_judge` JSON schema, and fail loudly if any response hits `length` or `max_tokens`.
5. **Review quarantined output:** Every result appears fenced inside `<untrusted_micro_swarm ... trust_tier="unverified_micro_swarm">` on the Dashboard **Overview** burst strip and **Board & Swarms** summary — ready for a human or lead agent to promote selected items into real work cards.

[↑ Back to Top](#table-of-contents)

---

## 4. Step-by-Step Setup & Implementation Guide

### Step 1: Preview and Validate a Declarative Topology

Create `cns/topology.yaml` (declarative YAML only — max `64 KiB`, max `500` lines, zero symlinks or executable keys) or preview a built-in preset first:

```sh
# Preview a built-in peer-to-peer group topology with deterministic chord bridges
cns topology plan --preset peer_to_peer_groups --json

# Validate your repository's active cns/topology.yaml (or pass --topology-file)
cns topology check --json

# Inspect active topology rules and any recent sanitized denial audit rows
cns topology status --json
```

Pair structured deliberation panels with a matching topology preset directly during planning:

```sh
# Plan a formal debate panel mapped to the debate topology preset
cns panel plan --topic "Cache eviction strategy" --format formal_debate --topology debate --json
```

### Step 2: Configure Local Self-Hosted Inference Replicas

Define local/self-hosted model profiles (`vllm`, `sglang`, `llamacpp`, `ollama`, or `lmstudio`) inside your gitignored `0o600` `.cns-local/models.json`. Store only environment variable names (such as `VLLM_API_KEY` or `SGLANG_API_KEY`) — never raw API keys.

- **Default egress rule:** Only loopback (`127.0.0.0/8`, `::1`) and public HTTPS endpoints are permitted.
- **Private-LAN GPU opt-in:** RFC1918 addresses (`10.x`, `172.16.x`, `192.168.x`, `fc00::/7`) are allowed **only** when explicitly pinned inside local `0o600` `.cns-local/models.json`. Tracked YAML, cards, and MCP arguments cannot enable private-LAN pins.
- **Cloud metadata hard-block:** Metadata IPs and hostnames (`169.254.0.0/16`, `100.100.100.200`, `fe80::/10`, `fd00:ec2::254`, `metadata.google.internal`) remain blocked unconditionally.

Verify pool health, slot availability, and egress compliance offline:

```sh
# Inspect inference replica pool health, concurrency slots, and LAN-pin status
cns models pool status --json

# Offline-validate every replica endpoint against SSRF, egress, and LAN-pin policy
cns models pool check --json
```

### Step 3: Run a `$0` Micro-Swarm Dry-Run First

Always preview token counts, prefix-cache grouping, and worst-case USD ceilings before executing any network burst:

```sh
# Inspect recent sanitized micro-swarm burst summaries
cns micro-swarm status --json

# Run a $0 offline dry-run estimate (zero outbound calls by default)
cns micro-swarm run --primitive triage --items-file items.json --json
```

### Step 4: Execute an Opt-In Burst With Hard Caps

When you are ready to run live inference, pass `--execute` explicitly (and ensure your `cns/action_policy.yaml` permits the `spend` effect class if action policy gating is enabled):

```sh
# Execute an opted-in bounded micro-swarm burst against configured replicas
cns micro-swarm run --primitive screen --items-file items.json --max-concurrency 8 --max-usd-per-burst 0.50 --execute --json
```

> **Note:** On MCP, `cns_micro_swarm_run` is restricted exclusively to `--profile full` and keeps `owner_authorized_remote_private=false`. Compact profiles (`core`, `primitives`, `cloud_worker`, `inbox_only`) remain untouched, and `readonly`, `owner_readonly`, and `cos` receive read-only `cns_topology_status` and `cns_micro_swarm_status` only.

[↑ Back to Top](#table-of-contents)

---

## 5. Full Technical Specification & Reference Details

### 5.1 Declarative Topology Schema & Resolution Precedence

Config resolution follows strict precedence: explicit `--topology-file`, then `cns/topology.yaml`, then an inline `topology:` block inside `cns/cns_repo_config.yaml`. When none exist, enforcement is skipped completely for zero Tier-0 overhead.

| Field | Constraints / Allowed Values | Notes |
| :--- | :--- | :--- |
| `schema_version` | `1` (required) | Strict schema with `additionalProperties: false` |
| `preset` | `peer_to_peer_groups`, `hierarchical`, `debate`, `relay`, `custom` | `peer_to_peer_groups` adds deterministic chord bridges `g_i -> g_{(i + 2^k) mod G}` |
| `group_size` | `2..32` | Agents per group in grouped presets |
| `num_groups` | `1..64` | Total groups for chord expander calculation |
| `expander_degree` | `1..4` | Chord out-degree giving `O(1)` fan-in and `O(log G)` diameter |
| `max_rounds` | `1..64` | Upper bound on structured rounds |
| `enforce_sender_binding` | `bool` | Binds `(agent_id, role, group_id, topology_epoch)` in host orchestrator |
| `roles.<name>` | `direct`, `read`, `post`, `model`, `max_cost_tier`, `max_sends`, `max_chars`, `max_read`, `max_read_chars` | `max_cost_tier` ∈ `{zero, low, standard, frontier}`; `max_chars <= 2048` |

Panel format mapping converts `formal_debate -> debate`, `roundtable -> peer_to_peer_groups`, `open_dialectic -> hierarchical`, and `advisory_review -> relay`.

#### Board, Pod & Denial Audit Guarantees

- **Non-nested lock ordering:** Topology configs and host sender bindings are loaded strictly *before* acquiring `board_lock`.
- **Host-bound identity:** Spoofed `from_agent` or role assertions on topology-enforced boards fail closed (`spoofed_sender`). Verified human owners and leaders retain unconditional override over agent send caps (while still obeying privacy-scope monotonicity).
- **Sanitized denial reasons:** `channel_disallowed`, `send_budget_exhausted`, `char_limit_exceeded`, `model_disallowed`, `scope_widening`, and `spoofed_sender`.
- **Pod privacy monotonicity:** Cloud workers and external pods never receive `local_private` messages across any topology edge.

### 5.2 Replica Prefix-Cache Affinity & LLM Router Hardening

The affinity router computes deterministic Jump Consistent Hashing on `(scope_id, repo_id, affinity_key, model_id)` across up to `64` replicas, keeping per-replica concurrency slots and circuit breakers (`healthy`, `degraded`, `circuit_open`).

| Security Guarantee | Mechanism |
| :--- | :--- |
| **DNS-Rebinding IP Pinning** | Outbound calls resolve and validate IPs once and pin them inside TLS/HTTP handlers (`localhost` verified strictly to `127.0.0.0/8` or `::1`). |
| **Redirect & Proxy Isolation** | Redirects (`301`/`302`/`307`/`308`) are blocked unconditionally; ambient `HTTP_PROXY`/`HTTPS_PROXY` variables are bypassed by default on replica calls. |
| **Atomic Spend Reservation** | Lock-protected worst-case pre-flight spend reservation with post-call reconciliation; paid bursts fail closed if FinOps ledger reads error. |
| **Per-Replica Key Isolation** | API key env vars bind strictly per replica (empty key never inherits provider defaults); `VLLM_API_KEY`, `SGLANG_API_KEY`, bearer tokens, and URL query strings are redacted from error text. |
| **Wire Traits & Truncation** | Supports `json_schema`, `structured_outputs` / `guided_regex` (vLLM/SGLang), `grammar` (llama.cpp), and `enable_thinking` / Ollama `think`; fails loudly on `finish_reason` in `{length, max_tokens}`. |

FinOps records `replica_id`, `affinity_hit`, `prompt_tokens`, `cached_tokens`, and failovers — surfacing **Prefix-Cache Hit %**, **Affinity Stickiness %**, **Estimated Prompt Tokens Saved**, and **Failover Count** in the Dashboard **FinOps** tab (hidden when unused).

### 5.3 Micro-Swarm Engine, Primitives & Hard Ceilings

All six built-in primitives validate outputs against strict typed JSON schemas (`required`, `enum`, `additionalProperties: false`, ReDoS-safe anchored regexes capped at `256` chars and schema depth `6`): `triage`, `screen`, `rubric_judge`, `ensemble`, `red_team`, and `duel_par`.

| Ceiling | Default Fallback | Hard Upper Limit |
| :--- | :--- | :--- |
| `max_agents` | `64` | `10,000` (loopback/sim) · `512` (remote) |
| `max_concurrency` | `16` | `128` (bounded per-replica semaphores) |
| `max_calls` | `256` | `10,000` |
| `max_output_tokens_per_call` | `512` | `4,096` |
| `max_total_tokens` | `250,000` | Configurable per burst |
| `wall_timeout_seconds` | `120.0s` | `600.0s` |
| `max_usd_per_burst` | `$1.00` | Enforced via atomic pre-flight reservation |

Non-loopback remote endpoints clamp prompt inputs to public scope unless explicitly owner-authorized, and unconditionally strip raw credentials and concrete enclave URIs (`cns+enc://`, `enclave://`). Every output is unconditionally wrapped in `<untrusted_micro_swarm ... trust_tier="unverified_micro_swarm">` after sanitization and suspicious-content scanning.

### 5.4 CLI, MCP Profile Matrix & Formal Proofs

| Surface | Details |
| :--- | :--- |
| **CLI Commands** | `cns topology check\|status\|plan`, `cns micro-swarm status\|run [--execute]`, `cns models pool status\|check`, `cns panel plan\|apply --topology <preset_or_path>` |
| **MCP Profiles (`95` Total)** | `readonly=50`, `owner_readonly=50`, `inbox_only=2`, `primitives=7`, `cloud_worker=14`, `core=20`, `cos=92`, `full=95`. `cns_topology_status` and `cns_micro_swarm_status` are read-only on `readonly`/`owner_readonly`/`cos`/`full`; `cns_micro_swarm_run` is `full`-only. Denied known tools return `allowed_profiles` on `ProfileDeniedError`. |
| **Lean 4 Gate Matrices** | `MicroSwarmDispatchGateMatrix.lean` (`256` states), `TopologyAccessGateMatrix.lean` (`192` states), `ReplicaAffinityRouteGateMatrix.lean` (`128` states), `ScaleAdvisorGateMatrix.lean` (`32` states), `AutopilotMicroSwarmGateMatrix.lean` (`256` states) — live-exported from Python (`123` total modules / `1,058` public / `1,262` total theorems). |
| **TLA+ Concurrency Models** | `CnsMicroSwarmBackpressure.tla` (semaphore release + atomic budget), `CnsTopologyBudgetEnforcement.tla` (locked budget vs TOCTOU + owner override), and `CnsAutopilotMicroSwarmDispatch.tla` (kill-switch preemption, atomic spend reserve, S5 quarantine, zero mutation authority) — `26` total models (`57` configs). |

### 5.6 Scale & Workload Advisor, Opt-In Autopilot Micro-Swarm Routing & Hub v1.3 Mirror (`v2.18.0`)

Solo repositories stay completely quiet below configured thresholds. When concurrency, backlog queue size, or local inference endpoints cross configurable thresholds, the offline **Scale & Workload Advisor** (`framework/cns_scale_advisor.py`) surfaces concise, dismissible recommendations with zero network traffic and zero disk writes:

| Hint ID | Default Threshold | Trigger & Recommended Preview Command |
| :--- | :--- | :--- |
| `scale_advisor_topology` | `>= 8` concurrent active agents (without `cns/topology.yaml` or inline `topology:`) | Suggests `peer_to_peer_groups` (`>= 12`) or `hierarchical` (`8..11`) via `cns topology plan --preset <preset> --json` |
| `scale_advisor_micro_swarm` | `>= 20` untriaged inbox + open backlog classification/rubric items | Suggests `$0` dry-run `cns micro-swarm run --primitive triage\|rubric_judge --items-file <file> --json` |
| `scale_advisor_replica_pool` | `>= 2` local/LAN inference endpoints in `.cns-local/models.json` without a replica pool | Suggests `cns models pool status --json` (denied under `exclude_private` / public viewers; cloud metadata IPs blocked) |

Surface advisories via `cns hints`, `cns next`, `cns doctor` (`DOC-25`, info-only), or the hidden-when-empty Overview banner (`#scaleAdvisorBanner`, backed by `GET /api/hints` and CSRF/writable-gated `POST /api/hints/dismiss`). Dismissals persist in `0o600` `.cns-local/hints_state.json`. Tune thresholds under `scale_advisor:` in `cns/cns_repo_config.yaml`.

```sh
# Inspect active scale advisories (zero output noise below thresholds)
cns hints list --json

# Permanently dismiss one advisory locally (0o600 .cns-local/hints_state.json)
cns hints dismiss scale_advisor_topology
```

- **Opt-In Autopilot `micro_swarm` Step Routing (`framework/cns_autopilot_kernel.py`, `modules/autopilot/autopilot.py`):** `resolve_autopilot_step_class_route()` and `run_autopilot_micro_swarm_step()` default to opt-in `False` and `$0` dry-run (`execute=False`), enforce pre- and post-run kill-switch preemption (discarding output if tripped mid-run), require single-use `ActionPolicy` approval + atomic spend reservation for execution, clamp remote prompts via `PRIV-06`, unconditionally quarantine outputs under `S5` `<untrusted_micro_swarm>`, and hold zero direct write or claim authority (`can_mutate=False`, `can_claim=False`).
- **Hub v1.3 Schema Mirror (`docs/schemas/hub-protocol-v1.schema.json`, `framework/cns_hub.py`, `framework/cns_join.py`):** Mirrors optional `topology_preset` and `micro_swarm_rubric` (`advisory_only: true`, zero Cred effect, `max_usd_per_burst` `0..5` default `0.25`, `<= 16` unique criteria `<= 120` chars). `cns join --hub` previews `cns topology plan --preset <preset>` and dry-run rubric commands while fencing untrusted rubric criteria inside `<untrusted_hub_rubric_criterion>` tags.
- **Autonomous Runtime Scale Adaptation & Historical Dry-Run Estimates (`v2.19.1`):** `scale_advisor.auto_adapt_mode` defaults to `"safe_local"` (`"off"` | `"safe_local"` | `"full"`), automatically applying ephemeral `0o600` `.cns-local/scale_runtime.json` topology overlays with 2-tick hysteresis (loaded by `cns_topology.load_topology()` only when no explicit `cns/topology.yaml` exists), `$0` loopback/LAN replica KV-cache affinity, and `$0` micro-swarm dry-run previews — surfaced in `cns hints list --json` and `GET /api/hints`, backed by Lean 4 `#128` (`ScaleAutoAdaptGateMatrix.lean`), TLA+ `#29` (`CnsScaleAutoAdaptHysteresis.tla`), Sim-Lab `#31`, and a 30-minute presence TTL (`1800s`) that excludes `idle`/`paused` sessions. `cns micro-swarm run` and `POST /api/micro-swarms/dry-run` also report a historical average-output estimate (`estimated_historical_output_tokens`, `estimated_historical_cost_usd`, `historical_sample_count`) alongside worst-case bounds, and host-bound `owner` role broadcasts to `@all` are allowed under `cns/topology.yaml` while keeping `PRIV-06` scope-widening fail-closed.

### 5.7 Troubleshooting & Operational Limits

- **`ProfileDeniedError` listing `allowed_profiles`:** Your active MCP server profile does not include that tool. Either switch the client to an explicitly listed profile (for example `readonly` or `full`) or run the equivalent CLI command — agents can never self-escalate profiles.
- **Unpinned private-LAN replica rejected:** Move any `allow_private_lan_replicas`, `allowed_lan_cidrs`, or `allowed_lan_hosts` keys out of tracked YAML into your local gitignored `0o600` `.cns-local/models.json`.
- **No direct disk/network bypass:** `cns_topology.py`, `cns_replica_router.py`, and `cns_micro_swarm.py` carry zero direct network imports and zero raw file IO; all outbound HTTP remains centralized inside `cns_llm_router.py`.
- **Simulated vs. real GPU throughput:** Local dry-run estimates and TLA+/Lean proofs verify safety boundaries, not inference speed or model accuracy; benchmark target models on representative workloads before scaling paid bursts.

[↑ Back to Top](#table-of-contents)

---

## Related Documentation

- [All Operational Handbooks](README.md)
- [Model Routing & API Keys Handbook](MODEL_ROUTING_AND_API_KEYS_HANDBOOK.md)
- [Chief of Staff MCP Handbook](CHIEF_OF_STAFF_MCP_HANDBOOK.md)
- [Formal Verification Handbook](FORMAL_VERIFICATION_HANDBOOK.md)
- [CLI Reference](../CLI_REFERENCE.md)
- [Agent Permissions](../AGENT_PERMISSIONS.md)
- [Dashboard Tour](../DASHBOARD_TOUR.md)
- [FAQ](../FAQ.md)
- [Security Model](../../SECURITY.md)

[↑ Back to Top](#table-of-contents)
