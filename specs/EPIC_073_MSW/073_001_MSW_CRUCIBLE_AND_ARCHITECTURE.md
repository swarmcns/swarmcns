---
id: 073_001_MSW
epic: EPIC_073_MSW
title: "Adversarial Crucible Synthesis & Technical Architecture — Micro-Swarms, Topologies & Replica Cache Affinity"
status: active
created: "2026-12-29"
updated: "2026-12-29"
---

# 073_001_MSW — Crucible Synthesis & Technical Architecture

This document locks the resolved engineering, security, formal-verification, and UI contracts from the 3-lens Adversarial Crucible (`A01` Architecture & Seams, `A02` Red-Team Security, `A03` UX/UI & Premise Check) and Round-2 cross-examination.

---

## 1. Premise Check & Anti-Bloat Guardrails

1. **Core user pain solved:**
   - Frontier coding agents (with worktrees, bash, tests, and long reasoning trajectories) are overkill for high-volume cognitive primitives such as bulk hypothesis screening, rubric scoring, document/issue triage, ensemble estimation, or Hub Duel par-bots.
   - Multi-agent `.cns-board/` and pod workflows lack a single declarative per-role access/budget matrix constraining who may message whom, how many sends/chars are allowed, and which model tier a role may invoke.
   - Multi-replica self-hosted inference pools (`vLLM`, `SGLang`, `llama.cpp`, `Ollama`) thrash KV prefix caches when stateful agents round-robin across replicas.
2. **Hard anti-bloat guardrails:**
   - **Zero** mandatory GPU, CUDA, vLLM, Rust, or C++ dependencies for `pip install swarmcns`.
   - **Zero** new top-level Dashboard tabs; **zero** UI clutter for Tier-0 solo repos.
   - **Zero** visual drag-and-drop topology graph editor (operators author YAML or pick built-in presets; Dashboard shows a compact read-only visual graph + Role × Budget matrix + denied-send badges).

---

## 2. Pre-Existing Security & Architecture Seams Fixed in Scope

| ID | Severity | Location | Finding | Resolution in `EPIC_073_MSW` |
|---|---|---|---|---|
| **S1** | **P0** | `framework/cns_llm_router.py:947-1117` | DNS-rebinding TOCTOU (`validate_outbound_llm_url` discards resolved IPs; `_build_llm_opener` uses stock `HTTPSHandler`), `localhost` not resolved to confirm loopback, ambient `HTTP_PROXY` only bypassed on loopback. | Pin resolved IPs via `cns_webhooks._PinnedSSRFHTTPSHandler` + `cns_hub_client._PinnedLoopbackHTTPHandler`; resolve `localhost` strictly to `127.0.0.0/8` or `::1`; disable ambient env proxies by default on replica calls (`S1-01`). |
| **S2** | **P0** | `framework/cns_llm_router.py:2856-2960`, `4457-4468` | Concurrent spend-cap overshoot race (no pre-flight reservation) + silent `Exception: pass` when reading budget ledgers. | Lock-protected atomic pre-flight worst-case spend reservation + post-call reconciliation + fail-closed ledger read errors on paid bursts (`S1-01`). |
| **S4** | **P1** | `framework/cns_board.py:4309-4356` | Caller-asserted `from_agent` / `role` on board posts could spoof privileged roles to bypass topology limits. | Bind `(agent_id, role, group_id, topology_epoch)` in host orchestrator/harness; reject unbound/spoofed roles on topology-enforced boards; preserve unconditional `human_owner` / verified leader override (`S1-02`). |
| **S5** | **P1** | `framework/cns_security.py:265-272` | `fence_untrusted()` skips wrapping when `trust_tier == "local_self"` (solo default). | Unconditionally assign `trust_tier="unverified_micro_swarm"` to every micro-swarm completion even in solo mode and wrap in `<untrusted_micro_swarm ...>` after `sanitize_untrusted_text()` + `scan_suspicious_content()` (`S1-04`). |
| **N1** | **Arch** | `framework/cns_replica.py:1-35` | `cns_replica.py` / `cns replica` already exists for S3/R2 off-host repository backup replicas. | Name inference affinity module `framework/cns_replica_router.py` and expose CLI under `cns models pool status|check` (`S1-03`, `S2-01`). |

---

## 3. Module Architecture & Data Contracts

### 3.1. `framework/cns_llm_router.py` & `framework/cns_models.py` (`S1-01`)
- Add `"micro_swarm"` to `TASK_SURFACES` (opt-in, `$0` local default).
- Add first-class local/self-hosted presets for `"vllm"`, `"sglang"`, `"llamacpp"` (`kind: "openai_compat"`, `cost_tier: "zero"`, loopback default) and sync `"sglang"` into `cns_models.LOCAL_PROVIDERS`.
- Extend `apply_effort_to_payload()` for `openai_compat`/`vllm`/`sglang`/`llamacpp`/`ollama` to support:
  - `response_format: {"type": "json_schema", "json_schema": ...}` (strict JSON schema),
  - Engine-native constrained outputs (`structured_outputs` / `guided_regex` for vLLM/SGLang, `grammar` for llama.cpp),
  - `enable_thinking: bool | None` (`chat_template_kwargs: {"enable_thinking": False}` on vLLM/SGLang, `think: False` on Ollama),
  - Mandatory fail-loud on `finish_reason in ("length", "max_tokens")`.
- Pass `replica_id` through to `LlmResult` and `cns_finops.record_usage()`.
- Scrub `VLLM_API_KEY`, `SGLANG_API_KEY`, custom bearer headers, and replica URL query strings in `cns_secret_patterns.py` and `_redact_http_error_text()`.
- Keep `_NoRedirectHandler` unconditionally enabled and bind API key env vars strictly per replica (`SAFE_ENV_VAR_RE`; never forward replica A's key to replica B on failover).

### 3.2. `framework/cns_topology.py` (`S1-02`, 100% Offline, Zero Raw IO)
- **Config Precedence:** Explicit `--topology-file` > `cns/topology.yaml` > `topology:` block inside `cns/cns_repo_config.yaml` (strictly declarative, `<= 64 KiB`, `<= 500` lines, symlink & executable-suffix rejected per Thin-Repo rules).
- **Schema (`schema_version: 1`, `additionalProperties: false`):**
  - `preset`: `peer_to_peer_groups | hierarchical | debate | relay | custom`
  - `group_size`: `int` (`2..32`, default `8`)
  - `expander_degree`: `int` (`1..4`, default `2`; deterministic chord bridges `g_i -> g_{(i + 2^k) mod G}` giving `O(1)` per-agent fan-in and `O(log G)` diameter)
  - `max_rounds`: `int` (`1..64`)
  - `roles`: map of role name -> `RoleAccess`:
    - `direct: list[str]` (permitted direct target roles)
    - `read: list[str]` (permitted channels/boards)
    - `post: list[str]` (permitted channels/boards)
    - `model: str | None` + `max_cost_tier: zero | low | standard | frontier`
    - `max_sends: int` (per round / total)
    - `max_chars: int` (`<= cns_board.MAX_MESSAGE_BYTES`)
    - `max_read: int` + `max_read_chars: int`
- **Board / Panel / Pod Integration:**
  - `cns_board.post_message()` loads/resolves topology **before** acquiring `board_lock` (obeying non-nested lock ordering) and enforces access + send/char budgets inside `board_lock`, recording compact sanitized denial rows (`channel_disallowed`, `send_budget_exhausted`, `char_limit_exceeded`, `model_disallowed`, `scope_widening`, `spoofed_sender`).
  - `human_owner` / verified leader directives unconditionally override agent send caps.
  - `cns_pods.py` enforces scope monotonicity (`scope_rank(src) <= scope_rank(dst_channel_max_scope)`); `cloud_worker` and external pods never receive `local_private` messages through any topology edge.
  - `/cns-panel` (`cns panel --topology`) maps `formal_debate -> debate`, `roundtable -> peer_to_peer_groups`, `open_dialectic -> hierarchical`, `advisory_review -> relay`.

### 3.3. `framework/cns_replica_router.py` (`S1-03`, 100% Offline, Zero Raw IO)
- **Affinity Routing:** Deterministic jump-hash / consistent-hash key `(scope_id, repo_id, affinity_key, model_id)` (where `affinity_key` is `agent_id`, `epic_id`, or `subtree_id`) mapped across `<= 64` allowlisted replicas.
- **Health & Failover:** Tracks per-replica health (`healthy | degraded | circuit_open`), active concurrency slots, and deterministic secondary failover preserving egress/SSRF invariants (never relaxing TLS/scope rules on failover).
- **Private-LAN GPU Opt-In:** Default strictly loopback + public HTTPS. Private LAN GPU pods (`10.x`/`172.16.x`/`192.168.x`) allowed ONLY when operator-pinned inside gitignored `0o600` `.cns-local/models.json` (`allow_private_lan_replicas: true` + explicit host/CIDR pin; `allow_insecure_lan_http: true` per replica if non-TLS LAN) — NEVER honored from tracked YAML, cards, or MCP arguments. Cloud metadata IPs (`169.254.0.0/16`, `fe80::/10`, `fd00:ec2::254`, `100.100.100.200`, `metadata.google.internal`) remain unconditionally blocked.
- **FinOps Prefix-Cache Telemetry:** Records `replica_id`, `affinity_hit` (sticky vs. failover), `prompt_tokens`, `cached_tokens`, and latency into `cns_finops.py`, surfacing aggregate Prefix-Cache Hit %, Affinity Stickiness %, Estimated Prompt Tokens Saved, and Failover counts.

### 3.4. `framework/cns_micro_swarm.py` (`S1-04`, Zero Direct Network Imports, Zero Raw IO)
- **Zero-Network Default & Dry-Run First:** Unconfigured runs execute `$0` local dry-run / cost estimation only. Network execution requires explicit opt-in (`opt_in: true` / `--execute`) and passes `ActionPolicy` (`effect_class="spend"`).
- **Execution Engine:** `concurrent.futures.ThreadPoolExecutor` bounded by `max_concurrency` (fallback `16`, hard max `128`) and per-replica `Semaphore` slots. Groups items by canonical `shared_system_prefix` + `replica_id` to maximize KV prefix-cache reuse.
- **Hard Ceilings (central config + safe `*_FALLBACK`):** `max_agents` (fallback `64`; `<= 10_000` loopback/sim, `<= 512` remote unless explicitly overridden), `max_calls`, `max_output_tokens_per_call`, `max_total_tokens`, `wall_timeout_seconds` (`<= 600s`), `max_usd_per_burst` with atomic pre-flight worst-case reservation, immediate abort on kill switch.
- **Built-In Primitives:** `triage`, `screen`, `rubric_judge`, `ensemble`, `red_team`, `duel_par` — all validated against strict typed JSON schemas (`required`, `enum`, `additionalProperties: false`, ReDoS-safe anchored regexes with length caps).
- **Epistemic Quarantine & `PRIV-06`:** Every completion is unconditionally fenced in `<untrusted_micro_swarm agent_id="..." role="..." model="..." replica_id="..." trust_tier="unverified_micro_swarm">` and carries **zero autonomous mutation authority** (cannot edit cards, claim/release, approve tokens, or post human directives). Remote non-loopback endpoints automatically clamp prompt inputs to `ViewerContext.public_only()` unless explicitly owner-authorized, and unconditionally strip raw credentials and concrete enclave URIs.

---

## 4. Formal Verification & CI Ratchets

### Lean 4 Pure Decision Matrices (`formal/lean/CnsFormal/`, `#117`–`#119`, `0 sorry`, `0 axiom`)
1. **`#117 MicroSwarmDispatchGateMatrix.lean` (`2^8 = 256` states):** `(explicit_opt_in, endpoint_ssrf_pinned_ok, replica_allowlisted_or_loopback, scope_allowed_for_endpoint, action_policy_allowed, atomic_budget_reserved, caps_and_schema_ok, kill_switch_clear)`. Proves zero-network default, unpinned/SSRF denied, `PRIV-06` remote scope denied, unreserved paid burst denied, kill-switch dominance.
2. **`#118 TopologyAccessGateMatrix.lean` (`3 × 2^6 = 192` states):** `(action_kind, is_human_owner_or_leader, sender_identity_host_bound, edge_permitted, within_send_and_char_budget, model_tier_allowed, scope_monotonic_priv06_ok)`. Proves spoofed sender denied, scope widening denied, role model-tier escalation denied, `human_owner` override preserved.
3. **`#119 ReplicaAffinityRouteGateMatrix.lean` (`2^7 = 128` states):** `(pool_nonempty, primary_healthy, primary_circuit_closed, primary_slots_free, fallback_healthy_available, egress_compliant, lan_pin_authorized)`. Proves sticky primary when healthy+closed+free, deterministic failover, unpinned private LAN denied, egress never relaxed on failover.

### TLA+ Concurrency Models (`formal/tla/`, `#24`–`#25`, `_Fixed.cfg` + `_Buggy.cfg`)
- **`#24 CnsMicroSwarmBackpressure.tla`:** Semaphore acquire/release across replicas, sticky failover, atomic spend reserve/commit/refund, and emergency pause (proves zero semaphore leaks and zero budget overshoot).
- **`#25 CnsTopologyBudgetEnforcement.tla`:** Concurrent agent posts under `board_lock` enforcing `max_sends` + unconditional `human_owner` override (proves zero check-then-increment TOCTOU budget leaks).

### CI AST Ratchets (`scripts/check_cns_invariants.py`)
- `check_v217_micro_swarm_and_topology_ratchets`:
  - Assert `cns_topology.py`, `cns_replica_router.py`, `cns_micro_swarm.py` are NOT in `_V190_SANCTIONED_NETWORK_FILES`.
  - Assert `CORE_PROFILE_TOOLS` (`20`), `PRIMITIVES_PROFILE_TOOLS` (`7`), `CLOUD_WORKER_PROFILE_TOOLS` (`14`), `INBOX_ONLY` (`2`) are byte-for-byte frozen.
  - Assert `RESERVED_CLI_COMMANDS` includes `"micro-swarm"` and `"topology"`.
  - Assert private-LAN replica pins are rejected from tracked repo YAML and restricted to local `.cns-local/models.json`.
  - Assert `CORE_REQUIRED_EOS_FILES` (`cns_trust.py`) includes all 3 new modules and `scripts/export_cns_tables_to_lean.py` live-exports `#117`–`#119`.

---

## 5. Dashboard UI, API, 14-Locale i18n & `$0` Assistant Blueprint

- **API Routes (`framework/cns_site.py`):**
  - Read-only (viewer-isolated `ETag`/`304`, `PRIV-06` filtered): `GET /api/micro-swarms`, `GET /api/topology`, `GET /api/models/replicas`.
  - Write-gated (`ctx.writable` + `_check_csrf(ctx)` + `MAX_POST_BYTES` + `_resolve_request_viewer_or_400`, disabled in static exports): `POST /api/micro-swarms/dry-run`.
- **Zero-Tab-Bloat Pure-DOM UI (`framework/site_assets/app.js` + `styles.css`):**
  - **Overview (`#overviewMicroSwarmHost`):** Hidden when unused; compact collapsible recent-burst strip (status, protocol badge, privacy-scope pill, pure-SVG mini histogram, cost/call summary, `💬 Explain This`).
  - **Board & Swarms (`#boardTopologyHost` + `Bursts` chip in `#boardHscChannelHost`):** Hidden when unrestricted & `0` denials; compact pure-SVG directed role graph + Role × Channel/Model/Budget matrix (collapses to cards at `<= 560px`) + red/amber `Denied Sends` badge opening `#inspectorDialog` + plain-English Dry-Run Cost Estimator preview.
  - **FinOps (`#finopsReplicaCacheHost` + `#finopsMicroSwarmHost`):** Hidden when unused; Prefix-Cache Hit %, Affinity Stickiness %, Estimated Prompt Tokens Saved, Failovers, Micro-Swarm Burst Spend & Avg Cost/Vote (honoring `API` vs `Subscription` billing mode).
  - **Audit & Rules:** Compact read-only Topology Policy & Denied-Send Audit summary link.
  - **Settings → Models (Advanced):** Topology preset selector + Inference Replica Pool & Prompt-Cache Affinity panel (LTR-isolated `.ltr-iso` URLs + `Test Connection`).
  - **Mission Lenses (`cns-lens-widget.js`):** Reuse existing `kpi_strip`, `depth_histogram`, `key_value_table` primitives.
- **Compliance:** Zero `innerHTML`/`outerHTML`/`insertAdjacentHTML`/`document.write`, 100% sorted key parity across all 14 locales (`micro_swarm.*`, `topology.*`, `replica_pool.*`), RTL logical CSS + `.ltr-iso`, `390×844` mobile safety, `CNS_ASSISTANT_KNOWLEDGE.md` + `$0` handlers in `cns_control.py`, Handbook `#57`, FAQ, and SHA-256 synced `README.md` + `docs/i18n/`.
