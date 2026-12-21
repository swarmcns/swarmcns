# 059_001_CLD — Universal Cloud & Remote Agents Pack (Research & Architecture Spec)

**Epic:** `EPIC_059_CLD`
**Status:** Planned (ready for approval & execution)
**Target Release:** `v2.6.4` (focused patch) or `v2.7.0` (full feature minor release — owner choice)

## 1. Landscape Research: Major Cloud / Remote Agent Surfaces (2026)

| Platform | Runtime Model | Repo Setup / Bootstrap Surface | Secrets Injection | MCP Support | Network During Execution |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Google Antigravity Remote Agents** (`antigravity.google/docs/remote-agents/`) | Google-managed cloud VM/sandbox (`agy --remote-agent`, Web & Mobile at `antigravity.google.com/remote`) | `/env-setup` script + GitHub repo attachment | Antigravity Web UI Network Secrets / `.env` paste / CLI `/credentials` (`/creds`) | Native MCP (`mcp_config.json`, `/mcp`, Marketplace plugins) | Configurable / cloud sandbox |
| **Anthropic Claude Code Cloud** (`claude.ai/code`, `claude --cloud`) | Anthropic-managed isolated cloud container | Cloud Environment pre-execution setup script + `.claude/settings.json` / `.claude/skills/` | Cloud Environment Network Secrets UI | HTTP & stdio MCP (`claude mcp add --transport http`) + lifecycle hooks | Restricted allowlist by default |
| **OpenAI Codex Cloud** (`codex --cloud`, `codex exec --cloud`) | OpenAI-managed isolated Linux container | Environment setup script + `.codex/config.toml` (`[mcp_servers.<name>]`) | Codex Environment Secrets (`bearer_token_env_var`) | HTTP & stdio MCP (`codex mcp add`) | Internet disabled by default after setup |
| **Cursor Cloud Agents** (Background Agents) | Isolated remote Linux VM with cached disk snapshots | `.cursor/environment.json` (`baseImage`, `install`, `start`, `terminals`) + `.cursor/install.sh` | Cursor Cloud Agents Dashboard Secrets UI | HTTP & stdio MCP (`.cursor/mcp.json`) | Configurable |
| **GitHub Copilot Coding Agent** | Ephemeral GitHub Actions Linux VM triggered by Issue assignment | `.github/workflows/copilot-setup-steps.yml` (job `copilot-setup-steps`) | Repo Settings → Secrets → Actions/Agents (`$COPILOT_MCP_*`) | Repo Settings → Copilot MCP JSON (`type: "http"`, `tools: ["*"]`) | Restricted / Actions firewall |
| **Cognition Devin / OpenHands Cloud / Generic VM** | Cloud Linux container/VM | Portable shell setup (`cns/cloud_setup.sh`) + `AGENTS.md` | Provider Secrets UI / env vars | HTTP or stdio MCP (`cns mcp config --client devin`) | Configurable |

## 2. What SwarmCNS Already Has vs. Exact Gaps

### Already Shipped (`v1.9`–`v2.6.3`)
- **Cross-machine atomic claims:** `cns lease` (hidden Git CAS refs + monotonic fencing tokens, `CnsRemoteCasLease.tla`, `RemoteCasLeaseGateMatrix.lean`).
- **Streamable-HTTP MCP server:** `cns_mcp_http.py` (loopback-only behind Cloudflare Tunnel/Tailscale, SHA-256 bearer tokens, per-token `allowed_scopes`, rate limits, audit log).
- **Storage-Agnostic Multi-Scope SPI (`v2.6.0`):** `ScopeId` lattice visibility separating `public`, `repo_private`, and `local_private`.
- **Approved-Base PR Proof Packets:** `cns check-pr --strict` and `actions/cns-proof-check` verify claims, `owns_paths`, `protected_paths`, and `Git HEAD` receipts on every PR.
- **Local Autopilot runners & container detection:** `cns_sandbox.py`, `cns_clients.py`, and local CLI runners in `modules/autopilot/runners.py`.

### Exact 6 Gaps Closed by `EPIC_059_CLD`
1. **Least-Privilege `cloud_worker` MCP HTTP Tokens (`S1-01`):** Add `cloud_worker` profile to `cns_mcp_http.py` with mandatory `--ttl` expiration (default `4h`, max `24h`), mandatory `allowed_scopes` (never `local_private` by default), optional `--bind-epic` / `--bind-card` enforcement, hard exclusion of `HUMAN_ONLY_ESCAPE_TOOLS` and destructive admin tools, and a Lean 4 `decide` proof (`CloudWorkerTokenGateMatrix.lean`).
2. **Dual-Mode Coordination Architecture (`S1-02`):**
   - **Mode A (Git-Native / Air-Gapped Execution):** Works even when a cloud VM disables internet during coding (e.g., Codex Cloud default, strict Copilot firewall). Uses vendored `python3 cns/epic.py` (stdlib + `PyYAML`), branch `cns/cloud/<card_id>`, optional `cns lease acquire` during setup/push, `cns verify`, and Draft PR validated by `actions/cns-proof-check`.
   - **Mode B (Live Remote-MCP):** Connects the cloud VM to `https://mcp.<domain>/mcp` using an ephemeral `cloud_worker` bearer token injected solely via the provider's native Secrets UI (`$CNS_MCP_TOKEN`).
3. **Vendor-Neutral `cns cloud init` Generator (`S1-02`):** Single shared portable `cns/cloud_setup.sh` plus idempotent, zero-secret provider adapters for Antigravity Remote, Claude Cloud, Codex Cloud, Cursor Cloud (`.cursor/environment.json`), GitHub Copilot (`.github/workflows/copilot-setup-steps.yml`), and Devin/OpenHands/generic VMs.
4. **`PRIV-06`-Safe `cns brief --cloud` Self-Contained Prompt Packets (`S1-03`):** Emits a complete cold-start task packet (repo, branch, scope, acceptance, `owns_paths`, verify command, PR Proof rules — zero `local_private` leakage) via CLI, MCP (`cns_cloud_brief`), and 1-click Dashboard button (`S2-01`).
5. **Opt-In Cloud Runner Presets & Private-Card Dispatch Fence (`S1-03`):** Opt-in `antigravity-remote`, `claude-cloud`, `codex-cloud`, and `cursor-cloud` presets in `modules/autopilot/runners.py`, hard-blocked on `local_private` cards (`evaluate_cloud_dispatch_gate()`), plus `execution_env="cloud"` + `cloud_provider` FinOps tagging.
6. **`DOC-24` Cloud-Config Hygiene Audit & Multi-Vendor Handbook (`S1-03`, `S2-01`):** Read-only `cns doctor` check flagging raw tokens or `local_private` references in cloud setup files, paired with copy-paste recipes for all 6+ cloud agent platforms in `docs/handbooks/CLOUD_WORKERS_AND_SANDBOX_HANDBOOK.md`.
