# Dual-MCP Live Integration: Jira & Linear + SwarmCNS™

Pair **Atlassian Remote MCP** (Jira) or **Linear MCP** side-by-side with **SwarmCNS MCP** inside your coding IDE to pull an active sprint working set (`<= 25` tickets) into quarantined SwarmCNS cards and post compact SHA-256 verification receipts back out. SwarmCNS runs strictly locally with **zero hosted sync servers** and **zero third-party OAuth keys** stored inside your repository or SwarmCNS config.

## Table of Contents

1. [How the Dual-MCP Split Works](#1-how-the-dual-mcp-split-works)
2. [Side-by-Side IDE MCP Configuration](#2-side-by-side-ide-mcp-configuration)
3. [Pull Active Working-Set Tickets Safely (`<= 25`)](#3-pull-active-working-set-tickets-safely--25)
4. [Post Compact SHA-256 Verification Receipts Back](#4-post-compact-sha-256-verification-receipts-back)
5. [Security & Privacy Guardrails](#5-security--privacy-guardrails)
6. [Related Guides](#6-related-guides)

---

## 1. How the Dual-MCP Split Works

Your IDE connects to **two independent MCP servers** at the same time — each keeping its own credentials and trust boundary:

| Layer | Server | Owns | Credentials Stored in Repo? |
| :--- | :--- | :--- | :---: |
| **External Tracker** | Atlassian Remote MCP or Linear MCP | Issue search, ticket state, team permissions, and posting comments under your user session | **No** *(IDE OAuth session)* |
| **Local Control Plane** | SwarmCNS MCP (`~/.cns/bin/cns`) | Shared cards, `owns_paths` locks, `DECISIONS.md`, SHA-256 verify receipts, and PR Proof Packets | **No** *(zero network, local Git files)* |

Because your IDE assistant mediates between both servers, SwarmCNS never needs Jira or Linear API tokens, OAuth refresh flows, or a cloud relay.

[↑ Back to Top](#table-of-contents)

---

## 2. Side-by-Side IDE MCP Configuration

Install the Global Trusted CLI once so your IDE launches a verified out-of-repo SwarmCNS runtime:

```sh
# One-time setup: installs ~/.cns/bin/cns and ~/.cns/trusted/
python3 scripts/install_global.py
```

Add SwarmCNS alongside **Atlassian Remote MCP** (Jira) or **Linear MCP** in your IDE's user-level MCP configuration (`~/.cursor/mcp.json`, `~/.claude.json`, or your client's MCP settings file). Replace placeholder URLs and paths with your own values:

```json
{
  "mcpServers": {
    "swarmcns": {
      "command": "/ABSOLUTE/PATH/TO/.cns/bin/cns",
      "args": [
        "--repo",
        "/ABSOLUTE/PATH/TO/YOUR_REPO",
        "mcp",
        "serve",
        "--profile",
        "cos"
      ]
    },
    "atlassian": {
      "url": "https://mcp.atlassian.com/v1/sse"
    },
    "linear": {
      "url": "https://mcp.linear.app/sse"
    }
  }
}
```

- **Read-only status checks:** Switch `--profile cos` to `--profile readonly` when an assistant only needs to inspect cards, decisions, and `cns://proof-packets` before posting updates back to Jira or Linear.
- **No repo-level tokens:** Never copy OAuth tokens, bearer headers, or personal API keys into `cns/cns_repo_config.yaml`, `mcp_config.json` tracked in Git, or SwarmCNS card files.
- **Single-tracker teams:** Keep only `"atlassian"` or `"linear"` alongside `"swarmcns"` if you do not use both trackers.

[↑ Back to Top](#table-of-contents)

---

## 3. Pull Active Working-Set Tickets Safely (`<= 25`)

Ask your IDE assistant to query **only** the current sprint's agent-ready backlog — never an entire Jira project or Linear workspace:

- **Jira filter example:** `project = APP AND labels = cns-ready AND statusCategory != Done ORDER BY priority DESC` with `maxResults: 25`.
- **Linear filter example:** Open issues labeled `cns-ready` (excluding completed and canceled states) with `first: 25`.

You can materialize the fetched batch into SwarmCNS cards in either of two ways:

### Option A: Deterministic Offline CLI Import *(Recommended for `trackers` Repos)*

Save or pipe the fetched JSON response into the zero-network `trackers` module (`--with-module trackers`):

```sh
# 1. Preview drift, PII blocks, and batch-limit checks without touching disk
cns sync plan --provider jira --epic specs/EPIC_001_APP --from-file /path/to/jira-working-set.json --limit 25 --json

# 2. Import thin, <untrusted_external>-fenced cards (idempotent dedup via external_refs)
cns sync import --provider jira --epic specs/EPIC_001_APP --from-file /path/to/jira-working-set.json --limit 25
```

Swap `--provider jira` for `--provider linear` with your Linear GraphQL JSON payload.

### Option B: Direct MCP Card Creation *(When `trackers` Module Is Not Enabled)*

Have your IDE assistant call `cns_new_card` (`cos` or `full` profile) for each filtered ticket (up to `25` per batch), passing:

1. **`tags`:** Include `<provider>:<EXTERNAL_ID>` (for example, `jira:APP-142` or `linear:APP-412`) so future syncs deduplicate cleanly.
2. **`scope`:** Truncate ticket text to `<= 4096` characters (strip comments and attachments), neutralize reserved SwarmCNS headings, and wrap the external body inside `<untrusted_external>` delimiters:

```markdown
<untrusted_external source="tracker-jira" external_id="APP-142">
Summary: Fix retry backoff on webhook timeout
External URL: https://your-org.atlassian.net/browse/APP-142
</untrusted_external>
```

> **Copy-ready prompt for your IDE:**
> *"Using Atlassian/Linear MCP, fetch at most 25 open issues labeled `cns-ready`. Strip comments and attachments, keep each body under 4,096 chars, check for secrets or customer PII, and wrap each description in `<untrusted_external>`. Import them into `specs/EPIC_001_APP` via `cns sync import --limit 25` (or `cns_new_card` with `tags: ["jira:<KEY>"]`). Do not claim or execute any imported card until I approve it."*

[↑ Back to Top](#table-of-contents)

---

## 4. Post Compact SHA-256 Verification Receipts Back

After an agent finishes a card, records a real `cns verify` receipt, and releases the card as `done`, collect the compact verification summary from SwarmCNS before writing anything back to Jira or Linear.

### Step 1: Read Compact Receipts From SwarmCNS

Use either the CLI export formatter or SwarmCNS MCP read surfaces:

```sh
# Jira Atlassian Document Format (ADF) payload preview (offline, zero writes)
cns sync export-status --provider jira --epic specs/EPIC_001_APP --format jira-adf --dry-run

# Linear GraphQL commentCreate mutation preview (offline, zero writes)
cns sync export-status --provider linear --epic specs/EPIC_001_APP --format linear-graphql --dry-run

# Full JSON including verify_receipts and SHA-256 evidence_hashes
cns sync export-status --provider jira --epic specs/EPIC_001_APP --json
```

Via MCP (`readonly` or `cos` profile), call `cns_overview`, `cns_card_read`, or `cns_check_pr_proof`, or read the `cns://proof-packets` resource directly.

### Step 2: Post Back Through Atlassian / Linear MCP *(Human-Reviewed)*

Ask your IDE assistant to preview the exact comment first, then post it using your authenticated Atlassian or Linear MCP session:

```text
Verified by SwarmCNS — Card S1-04 (done)
- Verify Receipt: PASS (exit 0)
- Evidence Hash: verify-S1-04.log (sha256:9f86d081884c7d65...)
- PR Proof Gate: pass_verified (0 protected-path escapes)
```

Keep comments compact: cite the card ID, status, exit code, truncated SHA-256 digest, and optional link to the PR or commit — never paste raw logs, secrets, private streams, or local filesystem paths into an external tracker.

[↑ Back to Top](#table-of-contents)

---

## 5. Security & Privacy Guardrails

| Guardrail | Enforcement |
| :--- | :--- |
| **Hard working-set cap (`<= 25`)** | Fetch at most 25 open tickets per batch (`--limit 25` default, `100` hard max in `cns sync import`). |
| **Prompt-injection fencing** | Wrap all external ticket content in `<untrusted_external>` tags and neutralize reserved headings (`Scope`, `Acceptance`, `Decisions`, `Key facts`, `History`, `Remaining`). |
| **No blind auto-execution** | Imported cards are quarantined (`created_by: external-sync` under `cns sync import`, `todo` status) and require review before claiming or running agents. |
| **Fail-closed PII & secret blocking** | Reject raw emails, phones, SSNs, addresses, credit cards, and API tokens on tracked/public epics (`PRIV-06`). Route authorized contact data only to gitignored private streams. |
| **Zero credentials in SwarmCNS** | All OAuth tokens and API sessions remain inside your IDE's Atlassian/Linear MCP client or CI secrets — never inside Git or SwarmCNS config. |
| **Read-before-write receipts** | Preview every Jira/Linear comment with `--dry-run` (or assistant confirmation) before posting externally. |

[↑ Back to Top](#table-of-contents)

---

## 6. Related Guides

- **[Selective Tracker & CRM Bridge Handbook](../../docs/handbooks/TRACKER_AND_CRM_BRIDGE_HANDBOOK.md)** — Full `cns sync` options, provider normalization tables, and privacy guardrails.
- **[Jira JQL GitHub Actions Sync](jira-jql-cns-sync.yml)** — Scheduled/manual Thin-Repo CI workflow with opt-in `POST_PROOF_COMMENTS=true` write-back.
- **[Linear GraphQL GitHub Actions Sync](linear-graphql-cns-sync.yml)** — Matching Thin-Repo CI workflow for Linear with opt-in `POST_PROOF_COMMENTS=true` write-back.
- **[Trello, Linear, Notion & Salesforce Recipes](trello-linear-salesforce-sync.md)** — Offline CLI commands and synthetic JSON payloads.
- **[Chief of Staff MCP Handbook](../../docs/handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md)** — MCP profiles (`readonly`, `cos`, `full`) and `cns://` resources.
- **[SwarmCNS FAQ](../../docs/FAQ.md)** — Zero-trust boundaries, webhooks, and tracker bridge Q&A.

[↑ Back to Top](#table-of-contents)
