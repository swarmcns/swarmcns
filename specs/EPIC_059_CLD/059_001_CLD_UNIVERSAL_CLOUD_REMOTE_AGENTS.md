# 059_001_CLD — Universal Cloud & Remote Agents Pack (Hardened Phase 0 Crucible Architecture Spec)

**Epic:** `EPIC_059_CLD`
**Status:** Approved by Project Owner (`D-20261220-06`) — Stage 1 In Progress
**Target Release:** `v2.7.0` (feature minor release — confirmed in `D-20261220-06`)

---

## 1. Landscape Research & Live Local CLI Verification (Dec 2026)

Live read-only probes against local binaries (`agy 1.5.31`, `claude 2.1.325`, `codex-cli 0.166.0`, `cursor-agent 2026.01.23`, `Docker 29.7.2` / `Colima 0.10.3`) surfaced critical CLI drift versus earlier assumptions (`agy run` and `codex --cloud` do **not** exist):

| Platform | Runtime Model | Repo Setup / Bootstrap Surface | Live Verified CLI / Dispatch Surface | Mode B HTTP MCP Schema & Secret Syntax | Network During Execution |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Google Antigravity Remote Agents** (`antigravity.google/docs/remote-agents/`) | Google-managed cloud VM/sandbox | `/env-setup` script (`sh ./cns/cns_templates/cloud/cloud_setup.sh` or `.cns-cloud/cloud_setup.sh`) + `GEMINI.md` marker | `agy --remote-agent --print --output-format json` (`--project <id>` optional); local builtin fix: `agy --print --output-format json` | Uses **`serverUrl`** (not `url`); register at VM boot via `agy mcp add --type http --header "Authorization: Bearer $CNS_MCP_TOKEN" cns "$CNS_MCP_URL"` (`0600` `$HOME`) | Configurable / cloud sandbox |
| **Anthropic Claude Code Cloud** (`claude.ai/code`) | Anthropic-managed isolated cloud container | Cloud Environment setup script + `CLAUDE.md` marker | `claude --cloud [description]` (`--environment <id>` optional; never `--remote-control` for cloud isolation) | Project HTTP MCP lives in **`.mcp.json`** (not `.claude/settings.json`): `"type": "http"`, `"url": "https://..."`, `"Authorization": "Bearer ${CNS_MCP_TOKEN}"` | Restricted allowlist by default |
| **OpenAI Codex Cloud** | OpenAI-managed isolated Linux container | Environment setup script + `AGENTS.md` marker | **`codex cloud exec --env <ENV_ID> [--branch <BRANCH>] [QUERY]`** (`codex cloud status\|list\|apply\|diff`) | `.codex/config.toml`: `[mcp_servers.cns]` with `url = "https://..."` and **`bearer_token_env_var = "CNS_MCP_TOKEN"`** (bare env var name, no `$`) | **Disabled by default after setup** (Mode A native) |
| **Cursor Cloud Agents** (Background Agents) | Isolated remote Linux VM with cached disk snapshots | `.cursor/environment.json` (`{"install": "..."}`) + `.cursor/rules/cns.mdc` | Interactive `-c/--cloud` composer picker (`cursor-cloud` preset ships `enabled=False` until configured with non-interactive command in `.cns-local/autopilot_runners.json`) | `.cursor/mcp.json` requires **`${env:CNS_MCP_TOKEN}`** (`env:` prefix mandatory) | Configurable |
| **GitHub Copilot Coding Agent** | Ephemeral GitHub Actions Linux VM | `.github/workflows/copilot-setup-steps.yml` (job ID `copilot-setup-steps`, `permissions: contents: read`, `actions/checkout@v4` with **`fetch-depth: 0`**) + `.github/copilot-instructions.md` | GitHub Issue assignment / PR workflow | GitHub Repo Settings → Copilot → Coding agent → MCP JSON (untracked snippet only; `$COPILOT_MCP_CNS_TOKEN`, explicit `cloud_worker` `tools` list — never `["*"]`) | Restricted Actions firewall (pushes `copilot/*` only) |
| **Cognition Devin** | Cloud Linux workspace | Workspace setup + `AGENTS.md` (`<= 16 KiB` boot window) | Web / API / `cns brief --cloud` | Runtime `cloud_setup.sh` writes untracked `~/.devin/mcp.json` (`0600`) | Configurable |
| **OpenHands Cloud / Generic POSIX VM** | Cloud Linux container/VM | `.openhands/setup.sh` delegating to portable POSIX `sh` `cloud_setup.sh` + `AGENTS.md` | Web / CLI / `cns brief --cloud` | Agent Canvas UI (`HTTP`/`SHTTP`) or runtime untracked `~/.openhands/mcp.json` (`0600`) | Configurable |

---

## 2. Hardened Phase 0 Crucible Contracts (4-Angle Synthesis)

### 2.1 Zero-Trust `cloud_worker` MCP HTTP Profile & Security Fencing (`S1-01`)
1. **Profile Registry & Monotonic Ceiling Clamping (`cns_mcp_http.py`, `cns_mcp.py`, `cns_config.py`, `cns_acp.py`, `McpProfileMatrix.lean`):**
   - Add `"cloud_worker"` to `VALID_MCP_PROFILES` and `VALID_MCP_HTTP_PROFILES`.
   - Replace strict `entry_profile == server_profile` equality in `verify_mcp_http_bearer()` with monotonic ceiling clamping (`profile_leq(token.profile, server_profile)`: `cloud_worker <= core <= cos <= full`), so a default `--profile core` HTTP listener honors `cloud_worker` tokens strictly at `cloud_worker` least privilege and never widens.
   - Add CLI `cns mcp token create|list|revoke` (`--profile cloud_worker --ttl 4h --scopes public [--bind-epic ...] [--bind-card ...]`).
2. **Mandatory TTL, Repo Binding & 2-Layer Auto-Revocation:**
   - Require `60 <= ttl_seconds <= 86400` (default `14400` = `4h`, max `24h`), UTC `expires_at`, and `repo_root_sha256` on every `cloud_worker` token. Fail closed (`401`) on missing/malformed/expired timestamps or repo mismatch. Live `Mcp-Session-Id` sessions expire immediately because bearer verification runs before `McpHttpSessionStore.validate()`.
   - **2-Layer Auto-Revocation:** (a) O(1) lock-free live status check in `verify_mcp_http_bearer()` against `<epic>/_cns/work/<bind_card>.md` (immediately fails `401` and lazily revokes as soon as a merged cloud PR or host `git pull` marks the card `done`/`deferred`/`dropped`/`moved` or removes it); (b) write-time revocation hooks strictly outside `epic_lock` in `epic.py:release_card()`, `epic.py:run_checkpoint()`, and `cns_card_lifecycle.py` (`archive`/`trash`).
   - Fix pre-existing `_scrub_secret_text()` (`cns_mcp_http.py:799`) to scrub `cns_mcp_*` alongside legacy `eos_mcp_*`, and fix dead `cns_mcp_http_profile` attribute check (`cns_mcp.py:3091`).
3. **Strict `CLOUD_WORKER_PROFILE_TOOLS` Allowlist (Zero Host-Worktree Split-Brain; `core=20` Untouched):**
   - Keep `CORE_PROFILE_TOOLS` strictly at `20` tools (`cns_cloud_brief` registers in `TOOL_REGISTRY` as `tier="read"`, raising total tools `87 -> 88`, **not** in `core`).
   - Exclude all `HUMAN_ONLY_ESCAPE_TOOLS`, all `cns_extensions`, `prompts/get`, `cns_inbox_add`, `cns_new_card`/`cns_bug`, `cns_checkpoint`, `cns_openapi_*`, `cns_email_*`, and **all host `_cns/work/*` mutators** (`cns_claim`/`cns_release`/`cns_card_status`) so a Mode B cloud VM never mutates the host laptop's Git worktree while simultaneously editing its own cloud PR branch.
   - **14-Tool Default `CLOUD_WORKER_PROFILE_TOOLS` Allowlist:**
     - *Read (10, viewer-scoped + epic-bound):* `cns_overview`, `cns_ready`, `cns_card_read`, `cns_cloud_brief`, `cns_search`, `cns_recall_related`, `cns_board_snapshot`, `cns_validate`, `cns_check_pr_proof`, `cns_preflight_check`.
     - *Gitignored Coordination/Telemetry Writes (4):* `cns_board_post`, `cns_followon_add`, `cns_usage_record` (forced `execution_env="cloud"`), `cns_request_human_permission`.
4. **`allowed_scopes` Lattice & Canonical `--bind-epic`/`--bind-card` Enforcement:**
   - Require explicit non-empty `allowed_scopes` on `cloud_worker` tokens (default `["public"]`; **`local_private` unconditionally forbidden** per `D-20261220-06`, zero unlock override). Centralize `_profile_allows_scoped_nonpublic(server)` across `cns_mcp.py` so enterprise `["public", "repo_private"]` tokens intersect strictly with `server.allowed_scopes`.
   - Require `--bind-epic` whenever `--bind-card` is set; enforce canonical resolved `(ep.name, clean_card)` matching across all argument aliases (`epic`, `epics`, `card_id`, `card`, `cards`, `source_epic`/`source_card`, composite `OTHER_EPIC/S1-01`).
5. **Solo-Mode Stored Prompt-Injection Fencing & Protected Paths:**
   - Tag `cloud_worker` board writes with `tool="mcp-cloud-worker"` (`cns_board.py` forces `trust_tier="unverified_peer"` and `<untrusted_cloud_worker>` XML fencing even in `solo` mode) and follow-on writes with `trust_tier="untrusted_runner_stdout"` (`tier_3_human`).
   - Tighten `cloud_worker` HTTP limits (`256 KB` body, batch size `8`, `30 req/min`) and add `.antigravity/**`, `.openhands/**`, `.devin/**`, `.cns-cloud/**` to `DEFAULT_PROTECTED_PATHS` (`cns_security.py`).
6. **Two Machine-Checked Lean 4 Matrices (`0 sorry`, `0 axiom`):**
   - `CloudWorkerTokenGateMatrix.lean` (`128` states = 7 booleans: `ttl_valid`, `token_live`, `repo_matched`, `requests_local_private`, `is_human_only_escape`, `tool_allowlisted`, `binding_matched` — `requests_local_private = true` unconditionally denies with `deny_local_private_scope`).
   - `CloudDispatchGateMatrix.lean` (`128` states = 7 booleans: `cloud_runner_opted_in`, `kill_or_pause_active`, `card_is_local_private`, `scope_allowed_for_posture`, `priv06_and_secrets_clean`, `quarantine_and_approval_clear`, `budget_and_lease_ok`, hosted purely in `cns_config.py` and re-exported by `cns_cloud_brief.py`).

### 2.2 Distributed Git, Merge-Conflict-Free Cloud PRs & 3-Tier Multi-Machine Claims (`S1-02`, `S1-04`)
1. **Card-Only / No-STATE-Mutation Cloud PR Mode (Zero Merge Conflicts Across Parallel PRs):**
   - Because GitHub server-side Squash/Rebase/Merge ignores `.gitattributes` custom merge drivers, `cns brief --cloud` and cloud runners strictly forbid `cns state`, `cns render`, and `cns checkpoint` inside cloud branches.
   - Cloud PRs commit **only** `owns_paths` + `_cns/work/<CARD_ID>.md` + `<epic>/evidence/verify-<CARD_ID>.log`. Coordinator runs `cns checkpoint` / `cns render` strictly post-merge. Two parallel cloud PRs with disjoint `owns_paths` have **zero `_cns/` file overlap**.
   - Mandate uppercase `[<EPIC_ID>/<CARD_ID>]` in PR titles and commit subjects (surviving lowercase provider branch prefixes like `cursor/s1-02-...` and `copilot/...`), and epoch-suffixed branch names `cns/cloud/<CARD_ID>-e<claim_epoch>` when CNS names the branch to prevent orphan retry collisions.
2. **Honest 3-Tier Multi-Machine Git-Sync Atomic Claim Architecture (multi-machine Git-sync stress-test):**
   - **Tier 1 — Mode B (Live Remote Streamable-HTTP MCP):** Immediate single-host serialization + `--bind-card` TTL token.
   - **Tier 2 — Mode A with Strict Git CAS Lease (`refs/cns/leases/<epic>/<card>` via `git push --force-with-lease`):** True cross-machine atomic claims with monotonic `fencing_token` (`CnsRemoteCasLease.tla`). Default cloud lease TTL = `14400s` (`4h`, within `86400s` max). For air-gapped VMs (Codex Cloud / Copilot firewall), acquire the CAS lease pre-dispatch on the host (`cns brief <ID> --cloud --acquire-lease` or Autopilot pre-dispatch). Opt-in CLI auto-wiring on `cns claim`/`release` via `--remote-lease` or explicit `leases.auto_acquire_on_claim: true` (zero regressions on offline `multi_user` test fixtures).
   - **Tier 3 — Mode A Optimistic Git Fallback (zero remote leases):** Honest eventual consistency during offline coding; fails closed at merge/CI via Git 3-way merge on `_cns/work/<ID>.md` and `cns check-pr --strict` `card_already_done_or_verified_at_base`.
3. **GitHub Squash/Rebase Merge Receipt Equivalence (`framework/cns_proof.py:1645-1786`):**
   - Fix `_check_git_head_drift()` (pure internal plumbing — **zero** `evaluate_pr_proof_gate()` / `PrProofGateMatrix.lean` signature churn) so a v2 receipt (`Owned Files SHA-256` present) survives GitHub Squash-Merge or Rebase-Merge onto an advanced `main` iff: (a) `receipt_commit` newly introduced the receipt (`_git_show_bytes(receipt_commit^1, rec_rel) is None`), (b) zero commits in `receipt_commit..HEAD` modified `owns_paths` (respecting `v2.6.3` `card_self_referential_excludes`), and (c) `compute_owned_files_sha256(git_rev=receipt_commit) == receipt_owned_sha256`.
   - Add optional `--verify-remote-lease` to `cns check-pr` to reject zombie cloud VMs whose `claim_intent_token` is older than the active remote `fencing_token`.
4. **Cross-Model `Writer != Auditor` Attribution on Cloud PRs:**
   - Pass explicit `--session-tool <provider>` + `--model-family <actual_writer_model>` in `cns brief --cloud` and Autopilot cloud presets.
   - When `require_cross_model: true`: cloud agent commits code + `cns verify` receipt (keeping `status: in_progress`) and opens a **Draft PR** for an independent cross-model auditor to run `cns release --status done --skeptic-by <auditor> --auditor-model-family <distinct_family>` (never instructing a cloud VM to self-forge auditor sign-off).

### 2.3 Air-Gapped Portability, Storage SPI Compliance & 7-Vendor `cns cloud init` (`S1-02`, `S1-03`)
1. **Air-Gapped `PyYAML`-Free Parity (`cns_yaml_fallback.py`, `_atomic.py`, `cns_privacy.py`, `cns_autopilot_kernel.py`, `runners.py`):**
   - Add `MarkedYAMLError = YAMLError` and multi-document `safe_load_all` / `load_all` to `cns_yaml_fallback.py` (fixing the P0 `AttributeError` crash in `cns_privacy.py:3753` on clean Linux VMs without `PyYAML`).
   - Add the 4-line fallback bootstrap to `_atomic.py`, `cns_config.py`, `cns_autopilot_kernel.py`, and `runners.py`.
2. **Tamper-Evident Static `cloud_setup.sh` (`DOC-04` / Pre-v2.7.0 Safe):**
   - Ship the 100% static POSIX `#!/bin/sh` (`set -eu`, zero bashisms, PEP-668 venv-safe + offline `$CNS_WHEELHOUSE` + zero-install Mode A exit-0 fallback) script at `framework/cns_templates/cloud/cloud_setup.sh` and register `"cns_templates/cloud/"` in `scripts/install.py::REQUIRED_PACKAGED_RUNTIME_ASSETS` (NOT `CORE_REQUIRED_EOS_FILES`, preserving 100% pre-v2.7.0 repo compatibility while hashing it into v2.7.0 `CNS_MANIFEST.json`).
   - `cns cloud init` writes repo-level `.cns-cloud/cloud_setup.sh` (outside `cns/`, or points adapters to `sh ./cns/cns_templates/cloud/cloud_setup.sh` when vendored), defaults Mode B to **runtime `$HOME` (`0600`) MCP registration** (writing repo MCP configs only when `--write-repo-mcp --mcp-url https://...` is explicitly passed), and refines `cns_trust.py:824-878` so pure `https://` env-var-only remote MCP entries do not false-positive as host `stdio` command traps.
   - All file I/O in `framework/cns_cloud.py` and `framework/cns_cloud_brief.py` uses `cns_storage.StoreRegistry.for_repo(eff_root)` (`raw_ceiling=0`, `atomic_ceiling=0`).
3. **`PRIV-06`-Safe `cns brief --cloud`, Cloud Runner Presets, `CLOUD_DISPATCHED` FinOps & `DOC-24` (`S1-03`):**
   - `build_cloud_brief()` hard-refuses `local_private`, locked/redacted, `_SCOPE_CONFLICT`, quarantined `INB-*`, and `hold: true` cards; omits `OWNER_INBOX`, sibling repos, user-home skills, and Hebbian writes; runs `check_priv06_references()` + `scan_secrets()` on rendered output.
   - Fix `cns_secret_patterns.py` to detect raw `cns_mcp_[A-Za-z0-9_-]{20,}` tokens; wire `DOC-24` (`cns_doctor.py`, `O_NOFOLLOW`, `auto_fixable=False`) scanning all 18 cloud/MCP config paths with zero false positives on `$VAR`/`${VAR}`/`${env:VAR}`/`${{ secrets.VAR }}`.
   - Add `execution_env`, `cloud_provider`, `delivery_mode` (`worktree_sync` | `remote_submit`), and `required_vars` to `RunnerSpec`; monotonically force `execution_env="cloud"` on cloud CLI flags so custom configs cannot spoof local; fix `resolve_runner()` to pass `include_presets=True`; gate unattended cloud runners behind `autopilot.allow_cloud_runners: false` (default OFF).
   - Add `CLOUD_DISPATCHED` to `JOURNAL_PHASES` + `JOURNAL_TERMINAL_PHASES` (preventing crash-reconciler false rewinds and `empty_diff` loops on remote submit exit `0`), holding `refs/cns/leases/*` and `status: in_progress` with `$2.00` cloud reservation floor + `max_cloud_dispatches_per_hour` (default `4`), and plumb `execution_env`/`cloud_provider` through `cns_device.py`, `cns_autopilot_kernel.py`, `cns_finops.py` (compatible with `v2.6.3` `billing_mode`), and `cns_finops_parsers.py`.

### 2.4 14-Locale Dashboard UX, `$0` Sim-Lab & Real Docker/Colima E2E (`S2-01`, `S2-02`, `S2-03`)
1. **Dashboard UX (`S2-01`):**
   - Card Inspector **Copy Cloud Agent Prompt** button (`GET /api/card/cloud-brief`, `Vary: _SCOPE_VARY_HEADERS`, `Cache-Control: no-store`) enforcing both viewer isolation AND `evaluate_cloud_dispatch_gate()` (unconditionally `403` on `local_private` cards even in local owner tab; button disabled with clear 2nd-person tooltip).
   - **Settings → Cloud Agents** panel (`GET /api/cloud/status` + CSRF/host/writable-guarded `POST /api/cloud/tokens/revoke`) displaying configured adapters, Mode A/B readiness, `DOC-24` status, and metadata-only `cloud_worker` token rows (zero raw tokens or `token_sha256` ever sent to DOM; copyable CLI mint command; `dir="ltr"` RTL-safe across all 14 locales).
2. **Permanent `$0` Sim-Lab (`cns sim-lab --suite cloud`) & Real Clean-Linux Docker/Colima E2E (`S2-02`):**
   - 2 permanent `$0` scenarios in `cns_sim.py` (`< 4s`, zero network imports via `_FakeSock`): `cloud_mode_a_airgapped_cas_and_pr_proof` and `cloud_mode_b_ttl_token_and_priv06_fence`.
   - Real Docker/Colima E2E (`tests/test_cloud_sim_and_docker_e2e.py`, gated cleanly via `_probe_docker_cli_and_daemon()`): Mode A clean `python:3.12-slim` container **without `PyYAML`** (`--network=none --cap-drop=ALL --security-opt=no-new-privileges`), Mode B container talking to loopback `cns_mcp_http` via ephemeral stdlib proxy + `allowed_hosts=("host.docker.internal",)` with live TTL/card-bound/expired/private assertions, and 2 parallel containers racing `cns lease acquire` and merging disjoint cloud PRs conflict-free into `main` + `cns check-pr --strict` PASS.
3. **Handbook, `$0` Assistant, 14 `docs/i18n/` Front Doors & 14 Version Manifests (`S2-03`):**
   - Expand `docs/handbooks/CLOUD_WORKERS_AND_SANDBOX_HANDBOOK.md` with copy-paste recipes for all 7 platforms + 3-tier multi-machine Git-sync claim guide; sync `README.md`, `QUICKSTART.md`, `docs/CLI_REFERENCE.md`, `docs/AGENT_PERMISSIONS.md`, `docs/FAQ.md`, `framework/CNS_ASSISTANT_KNOWLEDGE.md`, `framework/cns_control.py`, all 14 `docs/i18n/` front doors, and all 14 `2.7.0` manifests.

---

## 3. Hardened 8-Card Non-Overlapping Execution DAG

| Stage | Card | Title / Scope | Depends On | Pairwise-Disjoint `owns_paths` Highlights |
| :--- | :--- | :--- | :--- | :--- |
| **S1** | `S1-01` | `cloud_worker` MCP HTTP profile, TTL/scope/card binding, solo fencing & both Lean 4 gates (`CloudWorkerTokenGateMatrix`, `CloudDispatchGateMatrix`) | `[]` | `cns_mcp_http.py`, `cns_mcp.py`, `cns_config.py`, `cns_security.py`, `cns_acp.py`, `cns_board.py`, `cns_card_lifecycle.py`, Lean 4 matrices + exporter + `test_formal_lean.py` + `test_mcp_v190.py` |
| **S1** | `S1-02` | Air-gapped YAML parity, `cns cloud init` 7-vendor adapters, `cloud_setup.sh` template, `epic.py` CLI wiring & `cns_trust`/`install.py` sync | `[]` | `cns_cloud.py`, `cns_templates/cloud/cloud_setup.sh`, `cns_yaml_fallback.py`, `_atomic.py`, `cns_privacy.py`, `cns_clients.py`, `cns_trust.py`, `epic.py`, `scripts/install.py` |
| **S1** | `S1-03` | `PRIV-06` `cns_cloud_brief`, cloud runner presets, `CLOUD_DISPATCHED` FinOps & `DOC-24` hygiene audit | `[]` | `cns_cloud_brief.py`, `cns_doctor.py`, `cns_secret_patterns.py`, `cns_autopilot_kernel.py`, `cns_device.py`, `cns_finops*.py`, `modules/autopilot/*` |
| **S1** | `S1-04` | Squash/Rebase `Owned Files SHA-256` proof equivalence, remote lease TTL/fencing helpers & cloud model attribution | `[]` | `cns_proof.py`, `cns_remote_leases.py`, `cns_orchestrator.py`, `cns_llm_router.py`, `tests/test_cloud_git_proof_and_leases.py` |
| **S2** | `S2-01` | 14-locale Dashboard Copy Cloud Agent Prompt button & Settings Cloud Agents panel (metadata-only + revoke) | `S1-01..S1-04` | `cns_site.py`, `framework/site_assets`, `tests/test_v270_cloud_dashboard_ui.py` |
| **S2** | `S2-02` | Permanent `$0` `cns sim-lab --suite cloud`, clean-Linux Docker/Colima Mode A/B/Contention E2E & AST invariants | `S1-01..S1-04` | `cns_sim.py`, `scripts/check_cns_invariants.py`, `tests/test_cloud_sim_and_docker_e2e.py` |
| **S2** | `S2-03` | Multi-vendor Cloud Handbook, `$0` Assistant, 14 `docs/i18n/` front doors & 14 `2.7.0` manifests | `S1-01..S1-04` | `CNS_ASSISTANT_KNOWLEDGE.md`, `cns_control.py`, `cns_version.py`, 14 manifests, `instructions`, `docs`, `CHANGELOG.md`, `README.md`, `QUICKSTART.md` |
| **S3** | `S3-01` | Lean 4 `lake build`, Cross-Seam Hunt, Cold Cross-Model `@verifier` (`0 P0/P1/P2`), Gate 5/5B Browser QA & Gate 6 `v2.7.0` publish | `S2-01..S2-03` | `docs/VERIFICATION.md`, `specs/CNS_HOME.md` |
