# Human `/recap`, Anti-YOLO Decision Briefs & Cross-Session Finder Handbook

Reload full project context in under 15 seconds with a strict `<= 20`-line 5-section `/recap`, review high-stakes decisions safely with deterministic Anti-YOLO blast-radius briefs and custom 3rd-option replies, jump across active workstreams, and locate *"which chat did I do X in?"* in `<50ms` locally via privacy-partitioned SQLite FTS5.

## Table of Contents

1. [1. Executive Summary](#1-executive-summary)
2. [2. Real-World Use Cases](#2-real-world-use-cases)
3. [3. Concrete High-Level Worked Example](#3-concrete-high-level-worked-example)
4. [4. Step-by-Step Setup & Implementation Guide](#4-step-by-step-setup--implementation-guide)
5. [5. Full Technical Specification & Reference Details](#5-full-technical-specification--reference-details)
6. [Related Documentation](#related-documentation)

---

## 1. Executive Summary

Multi-agent and multi-chat work breaks down when humans have to re-read hundreds of lines of scrollback after a break, a context compaction, or a week away. Worse, hurried rubber-stamping of risky agent prompts ("YOLO approving") hides blast-radius changes to secrets, production deploys, IAM, or public visibility boundaries.

SwarmCNS closes that gap with four cohesive, offline, privacy-isolated building blocks:

- **Universal Human `/recap` (`framework/cns_recap.py`):** Produces a strict `<= 20`-line brief across exactly **5 sections** — Goal, Key Decisions & Settled Battles (including rejected/superseded choices and rewind records), Open Questions & Critical Risks, Artifacts & Code Touched, and Current Frontier / Exact Next Move — across CLI (`cns recap`), MCP (`cns_recap`), HTTP (`GET /api/recap`), IDE skill (`/recap`), and the Dashboard **Recap Drawer**.
- **Anti-YOLO Decision Context Briefs (`framework/cns_attention.py`):** Enriches every Owner Attention item with 2 crisp context lines, deterministic **Policy & Security Blast-Radius flags** (8 classes: `secrets`, `destructive_delete`, `prod_deploy`, `public_visibility`, `iam_auth`, `billing_spend`, `schema_migration`, `external_comms`), risk-level escalation (`critical | high | medium | low`), structured options that never blindly recommend approving high-risk actions, and an explicit **custom 3rd-option reply** path.
- **Active Workstreams Strip & Fast Cross-Session Finder (`framework/cns_recall.py`):** Aggregates the top 5–10 live/recent sessions and epics (`GET /api/workstreams`), and indexes sessions into privacy-partitioned FTS5 virtual tables (`session_fts_public` / `session_fts_private`) for `<50ms` local lookup (`cns find-session`, `cns recall --sessions`, `GET /api/sessions/find`).
- **Upgraded Shipped-Artifact `FO-*` Auto-Flush:** Automatically closes unlinked open `FO-*` decisions whose referenced repo paths and domain tokens unambiguously match an already-complete epic, while safeguarding genuinely open future decisions.

**Core guarantees:** Zero network imports in `cns_recap.py` and `cns_attention.py`, strict `PRIV-06` / `ViewerContext` non-oracle isolation, secret scrubbing on every rendered snippet, and live-exported Lean 4 `#130` (`RecapAndBriefGateMatrix.lean`, `128` states, `9` theorems, `0 sorry`, `0 axiom`).

[↑ Back to Top](#table-of-contents)

---

## 2. Real-World Use Cases

| Persona / Moment | Trigger | Practical Outcome |
| :--- | :--- | :--- |
| **Returning From Vacation / Weekend** | Opening a busy repo with 12 parallel chats and 4 active epics | Runs `/recap` or clicks **Recap** on any Active Workstream chip to reload goal, settled battles, risks, touched files, and next move in `<15s`. |
| **Skeptical Senior Engineer Trial** | Evaluating SwarmCNS without risking an existing repo | Runs the 60-Second Disposable Repo Trial (`instructions/DISPOSABLE_60S_TRIAL_PROMPT.md`) in `/tmp`, inspects `cns recap`, `cns attention`, and `cns find-session`, then deletes the folder cleanly. |
| **High-Stakes Approval Review** | An agent raises a decision touching `.env` secrets, prod deploys, or `PRIV-06` visibility | Anti-YOLO Brief flags `risk_level: critical` with exact flag pills, refuses to recommend blind approval, and offers structured alternatives plus a custom 3rd-option reply box. |
| **Finding Lost Context Across Chats** | *"Which chat did I change the RS256 token verifier in?"* | Runs `cns find-session "RS256 verifier"` (or uses Overview **Find Session**) for `<50ms` local FTS5 matching with 1-click Recap. |
| **Hygiene After Big Feature Waves** | Old unlinked `FO-*` chat decisions lingering after their target epic shipped | `cns gc --shipped --apply` auto-flushes decisions whose concrete artifact paths and domain tokens match a completed epic, keeping genuinely open items untouched. |

[↑ Back to Top](#table-of-contents)

---

## 3. Concrete High-Level Worked Example

An engineer returns after three days off to a repository with three active epics and an open `P0` decision asking to rotate production `.env` signing keys during an auth cutover.

1. **Instant context reload:** Inside Claude Code, Codex, or Antigravity, the engineer types `/recap` (or runs `cns recap`). Within one screen (`<= 20` non-empty lines), SwarmCNS prints the repo goal, adopted RS256 decision alongside the rejected HS256 proposal, the open `P0` decision, touched `src/auth/` paths, and the exact next card to claim.
2. **Locating the original session:** Curious where the RS256 design happened, the engineer runs `cns find-session "RS256 verifier"` and gets back the exact workstream and board thread in under `50ms`, clicking **Recap** directly in the Dashboard Active Workstreams strip.
3. **Safe Anti-YOLO decision:** Opening **Attention** (`cns attention`), the `P0` decision shows `CRITICAL` blast-radius pills (`secrets`, `prod_deploy`), 2 context lines tracing origin and surface, and structured choices where **Hold / defer** is recommended over blind acceptance. Instead of clicking Approve, the engineer submits a custom 3rd-option instruction:
   ```sh
   cns attention --resolve FO-20270101-002 --action custom --note "Stage new keys in vault first, then roll out canary."
   ```
4. **Automatic hygiene:** An older unlinked `FO-*` note referencing `plugins/herdr-swarmcns` and Herdr cockpit integration is automatically detected and closed by `cns gc --shipped --apply` once its shipping epic is marked `complete`.

[↑ Back to Top](#table-of-contents)

---

## 4. Step-by-Step Setup & Implementation Guide

### CLI Commands

```sh
# 1. Instant <=20-line 5-section human recap (whole repo, epic, or session/workstream)
cns recap
cns recap --epic specs/EPIC_001_APP
cns recap --session sess-auth-pub
cns recap --workstream "auth" --full
cns recap --exclude-private --json

# 2. Anti-YOLO Owner Attention Hub & custom 3rd-option reply
cns attention
cns attention --resolve FO-20270101-002 --action custom --note "Stage in vault before prod cutover."

# 3. Fast local FTS5 cross-session finder (<50ms warm query)
cns find-session "RS256 verifier"
cns recall --sessions "RS256 verifier" --limit 8 --exclude-private

# 4. Auto-flush shipped-artifact FO-* decisions (preview first, then apply)
cns gc --shipped --dry-run
cns gc --shipped --apply
```

### IDE Skill (`/recap`)

SwarmCNS ships the identical `cns-recap/SKILL.md` skill across all four agent bundles:

- `.agents/skills/cns-recap/SKILL.md`
- `plugins/agent-plugin/skills/cns-recap/SKILL.md`
- `plugins/antigravity-swarmcns/skills/cns-recap/SKILL.md`
- `plugins/claude-swarmcns/skills/cns-recap/SKILL.md`

Invoke `/recap` in any supported IDE or agent chat to run `cns recap` (or `cns_recap` MCP) and render the 5-section brief cleanly.

### 60-Second Disposable Repo Trial

Share or paste [`instructions/DISPOSABLE_60S_TRIAL_PROMPT.md`](../../instructions/DISPOSABLE_60S_TRIAL_PROMPT.md) into Claude Code, Codex, or Antigravity to test SwarmCNS in an isolated temp folder and delete it with zero trace.

[↑ Back to Top](#table-of-contents)

---

## 5. Full Technical Specification & Reference Details

### 5.1 Finite Gate (`evaluate_recap_and_brief_gate`, Lean 4 `#130`)

Exported directly from `framework/cns_recap.py` to [`formal/lean/CnsFormal/RecapAndBriefGateMatrix.lean`](../../formal/lean/CnsFormal/RecapAndBriefGateMatrix.lean) (`128` finite states, `9` public theorems, `0 sorry`, `0 axiom`):

| Precedence | Condition | Returned State |
| :--- | :--- | :--- |
| 1 | `target_is_private and (exclude_private or not viewer_can_see_private)` | `deny_private_viewer_isolation` |
| 2 | `not scope_matches` | `deny_scope_mismatch` |
| 3 | `has_critical_blast_radius and not (brief_has_context_and_options and custom_reply_available)` | `require_anti_yolo_brief` |
| 4 | `has_critical_blast_radius` | `allow_brief_with_guardrail` |
| 5 | otherwise | `allow_recap` |

### 5.2 Blast-Radius Flag Classes (`framework/cns_attention.py`)

| Flag ID | Severity | Signals Detected |
| :--- | :--- | :--- |
| `secrets` | `critical` | `.env`, API/private/signing keys, tokens, passwords, vaults, KMS |
| `destructive_delete` | `critical` | `rm -rf`, `DROP TABLE`, branch/bucket/repo deletes, force pushes |
| `prod_deploy` | `critical` | Production deploys, release tags, DNS, Cloudflare/Railway/K8s prod, PyPI publish |
| `public_visibility` | `critical` | `PRIV-06`, flipping private to public, external disclosure, open-sourcing |
| `iam_auth` | `high` | IAM, RBAC, OAuth/OIDC, ACLs, auth middleware, permission scopes |
| `billing_spend` | `high` | Paid APIs, spend caps, budgets, billing, Stripe, subscriptions |
| `schema_migration` | `high` | Database migrations, `ALTER TABLE`, backfills, storage format changes |
| `external_comms` | `medium` | Emails, DMs, social posts, webhooks, broadcasts, public PRs/issues |

Risk level escalates deterministically: any `critical` flag → `critical`; any `high` flag or `>= 2` flags → `high`; any `medium` flag → `medium`; otherwise `low`.

### 5.3 Privacy & Non-Oracle Surfaces

| Surface | Path / Name | Isolation Contract |
| :--- | :--- | :--- |
| **CLI Recap** | `cns recap` | `--exclude-private` suppresses private epics, decisions, paths, and `decision_ledger.json`; opaque `found=False` for unauthorized targets. |
| **MCP Recap** | `cns_recap` | `tier="read"`, `effect_class="read"`, outside `CORE_PROFILE_TOOLS` (`core=20` frozen; **`97` total tools**, `52/52/2/7/14/20/94/97`). |
| **HTTP API** | `GET /api/recap`, `GET /api/workstreams`, `GET /api/sessions/find`, `GET /api/kanban.json` | Viewer-isolated `ETag`/`304`, `Vary`, fail-closed viewer clearance. Fast `/api/kanban.json` hydrates active epics immediately while `/api/snapshot.json` loads in background. |
| **FTS5 Finder** | `session_fts_public` / `session_fts_private` | Separate SQLite virtual tables (`0o600`, graceful `LIKE` fallback); public queries never touch `session_fts_private`. |
| **Dashboard UI** | `#recapDrawer`, `#overviewWorkstreamsStrip`, `#attentionDrawer` briefs | Pure-DOM rendering (zero `innerHTML`/`insertAdjacentHTML`), 14-locale `i18n` + RTL support. |

### 5.4 Permanent Verification & Ratchets

- **Lean 4 `#130`:** `formal/lean/CnsFormal/RecapAndBriefGateMatrix.lean` (`128` states, `9` theorems, verified by `python3 -O scripts/export_cns_tables_to_lean.py --check`).
- **`$0` Sim-Lab `#33`:** `recap_anti_yolo_and_session_finder` (`cns sim-lab --suite recap` and included in `--suite all`, `33/33` scenarios).
- **Static Invariant Checks:** Automated AST ratchets in `scripts/check_cns_invariants.py` enforce zero network imports across the recap and attention modules, byte-identical `cns-recap` skills across all bundled plugins, Lean 4 `#130` registration with `0 sorry` / `0 axiom`, Sim-Lab `#33` registration, and presence of the 60-second disposable trial prompt.

[↑ Back to Top](#table-of-contents)

---

## Related Documentation

- [60-Second Disposable Repo Trial Prompt](../../instructions/DISPOSABLE_60S_TRIAL_PROMPT.md)
- [Self-Org, Modular Rules, Hooks & Unified Attention Handbook](SELF_ORG_HOOKS_AND_ATTENTION_HANDBOOK.md)
- [Hybrid Recall, `wake_on:` Triggers & Sim-Lab Handbook](RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md)
- [CLI Reference](../CLI_REFERENCE.md) · [Dashboard Tour](../DASHBOARD_TOUR.md) · [Verification](../VERIFICATION.md)
