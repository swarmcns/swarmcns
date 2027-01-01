# 080_001_RCP — Universal Human `/recap`, Anti-YOLO Briefs, Cross-Session Finder & Zero-Ceremony Onboarding

## 1. Universal Human Context-Reloading `/recap` (`framework/cns_recap.py`)

### Contract & Strict `<15s` Scannability Budget
- Default output is **strictly succinct (`<= 20` non-empty scannable lines by default, target `15–20` lines, `<15s` human read)** with zero wall-of-noise and clickable/file drill-down references. `--full` unlocks expanded details.
- Organized into exactly **5 required sections**:
  1. **Goal** — concise north star & current status for the selected repo, epic, or session/workstream.
  2. **Key Decisions & Settled Battles** — adopted choices AND what was rejected/superseded/rolled back and why (sourced from `DECISIONS.md`, `decision_ledger.json`, and negative-memory rewind records).
  3. **Open Questions & Critical Risks** — open Owner Attention decisions, `wait-human` cards, blocked cards, and high-severity (`P0`/`P1`) open bugs/risks.
  4. **Artifacts & Code Touched** — compact grouped paths (`owns_paths`, specs, recent verified receipts/commits).
  5. **Current Frontier / Exact Next Move** — active claimed card(s), top ready card(s), or exact next command/action.
- **Scopes Supported:** whole repo (active epics prioritized), specific `--epic <EPIC_ID>`, or specific `--session <SESSION_ID>` / `--workstream <NAME>`.
- **Strict `PRIV-06` / `ViewerContext` Isolation:**
  - Accepts `viewer: ViewerContext | None = None` and `exclude_private: bool = False`.
  - Fail-closed: if `exclude_private=True` or `viewer` lacks `local_private` (or target epic/session scope clearance), private epics, private decisions, private sessions, private paths, and `decision_ledger.json` are excluded completely (non-oracle: requesting a private epic/session without clearance returns an opaque not-found / empty scoped recap rather than revealing existence or titles).
  - Secret scrubbing applied to any freeform snippet before rendering.
- **Pure Finite Gate for Live-Exported Lean 4 `#130` (`RecapAndBriefGateMatrix.lean`):**
  - `evaluate_recap_and_brief_gate(viewer_can_see_private, exclude_private, target_is_private, scope_matches, has_critical_blast_radius, brief_has_context_and_options, custom_reply_available) -> str`
  - Returns one of deterministic decision states:
    - `deny_private_viewer_isolation`: target is private and (`exclude_private` or not `viewer_can_see_private`).
    - `deny_scope_mismatch`: target does not match viewer's permitted scope.
    - `require_anti_yolo_brief`: critical blast-radius flag present and brief is missing structured context/options or custom-reply path.
    - `allow_brief_with_guardrail`: critical blast-radius flag present with complete Anti-YOLO brief + custom-reply path.
    - `allow_recap`: safe read-only recap/brief emission.
- **Surfaces:**
  - CLI: `cns recap [--epic EPIC] [--session SESSION] [--workstream NAME] [--full] [--lines N] [--exclude-private] [--json]`
  - MCP: `cns_recap` (`tier="read"`, `effect_class="read"`, `idempotent_hint=True`, strictly outside `CORE_PROFILE_TOOLS` so `core=20` stays frozen; total tools `96 -> 97`, profile counts `52/52/2/7/14/20/94/97`).
  - IDE Skill (`/recap`): `cns-recap/SKILL.md` shipped in `.agents/skills/cns-recap/SKILL.md`, `plugins/agent-plugin/skills/cns-recap/SKILL.md`, `plugins/antigravity-swarmcns/skills/cns-recap/SKILL.md`, and `plugins/claude-swarmcns/skills/cns-recap/SKILL.md`.
  - HTTP API: `GET /api/recap` (`?epic=&session=&workstream=&full=0|1`, viewer-isolated `ETag`/`304`, `Vary`).
  - Dashboard UI: Pure-DOM `#recapDrawer` + topbar **Recap** button (`#recapToggleBtn`) + Cmd+K palette item + 1-click Copy Markdown Recap + drill-down links (`Open Card`, `Open Decision`, `Open Spec`, `Open Board`).

## 2. Anti-YOLO Decision Context Briefs & Follow-On Hygiene (`framework/cns_attention.py`)

### Structured Anti-YOLO Brief Contract
Every item returned by `collect_owner_attention()` (across all 5 categories, especially `decisions`, `action_approvals`, `owner_inbox`, `direct_mentions`, `awaiting_owner`) is enriched with a deterministic `brief` dict produced by `build_anti_yolo_brief(item, *, repo_root=None)`:
- `context_lines`: `list[str]` (1–2 crisp lines summarizing origin, affected scope/paths, and why human input is needed).
- `blast_radius_flags`: `list[dict[str, str]]` — deterministic Policy & Security Blast-Radius flags detected from paths, action class, title, summary, and protected-path patterns:
  - `secrets` (credentials, `.env`, keys, tokens, secret mounts)
  - `iam_auth` (RBAC, OAuth, permissions, scopes, ACLs, auth middleware)
  - `prod_deploy` (production deploy, release tag, DNS, Kubernetes prod, Cloudflare/Railway prod)
  - `destructive_delete` (`rm`, drop table, delete branch/bucket/repo, force push)
  - `public_visibility` (flipping private->public, `PRIV-06`, external disclosure)
  - `billing_spend` (paid APIs, cloud spend caps, budgets, billing)
  - `external_comms` (emails, social posts, public PR/issues, webhooks)
  - `schema_migration` (DB schema/migration, storage format change)
- `risk_level`: `"critical" | "high" | "medium" | "low"` derived deterministically from active `blast_radius_flags`.
- `options`: `list[dict[str, Any]]` (2–3 concise structured options `{id, label, summary, recommended}` derived from item options or deterministic category defaults).
- `recommendation`: concise 1-line recommended path + rationale.
- `custom_reply_prompt`: explicit 3rd-option / custom instruction hint (`"Or enter a custom direction / 3rd option..."`).

### Upgraded Stale `FO-*` Auto-Flush (`flush_shipped_followon_decisions`)
In addition to existing `source_epic`, `EPIC_NNN_XXX` regex, `vX.Y.Z` semver, and `>48h` unlinked chat TTL checks, `flush_shipped_followon_decisions()` also detects unlinked open `FO-*` decisions whose referenced repo paths and/or subject keywords unambiguously match an already-**complete** epic's delivered scope/title/paths (e.g., `FO-20261230-002` referencing `plugins/herdr-swarmcns` + Herdr v2 `herdr-app`/`hc` integration, already delivered by completed `EPIC_075_HRD`).
- Safeguards: requires BOTH (a) a concrete repo-relative path or distinct module/artifact reference present in the `FO-*` text that is delivered by a completed epic (confirmed in the completed epic's `EPIC.md` scope/title or done cards' `owns_paths`) AND (b) strong token overlap (`>= 2` non-stopword domain tokens) with that completed epic, AND (c) `completed_epic_updated >= fo_created` (or epic already `status: complete`), so genuinely open unshipped decisions are never wrongly flushed.

## 3. Active-Workstreams Recap Strip, Fast FTS5 Cross-Session Finder & Demo UX Fixes

### Active-Workstreams Recap Strip
- `collect_active_workstreams(repo_root, *, viewer=None, exclude_private=False, limit=10)` aggregates up to 10 live/recent workstreams from `presence.json`, `ambient.json`, active non-terminal epics, and recent board threads — sorted by recency, deduplicated, and strictly `PRIV-06`/`ViewerContext` filtered.
- Exposed via `GET /api/workstreams` (viewer-isolated `ETag`/`304`) and embedded compactly in `/api/overview.json` (`active_workstreams`, capped to 10).
- Rendered on Dashboard Overview as a compact **Active Workstreams** strip (5–10 chips/cards with status indicator, hover preview, 1-click **Recap** opening `#recapDrawer` for that workstream, plus inline **Find Session** search input).

### Fast Local FTS5 Cross-Session Finder (`framework/cns_recall.py`)
- Adds privacy-partitioned FTS5 virtual tables `session_fts_public` and `session_fts_private` plus `session_records` metadata table in the local SQLite recall DB (`0o600`), indexing sessions/workstreams (session ID, title, agent/tool, epic ID, card IDs/titles, decisions, touched file paths, and board handoff summaries).
- `find_sessions(repo_root, query, *, limit=10, viewer=None, exclude_private=False)` answers *"which chat/workstream did I do X in?"* in `<50ms` locally with strict `PRIV-06` noninterference (private sessions only indexed in `session_fts_private` and never queried when `exclude_private=True` or viewer lacks clearance).
- Exposed via CLI `cns find-session <query>` and `cns recall --sessions <query>`, and HTTP `GET /api/sessions/find?q=...`.

### Dashboard Live UX Snag Fixes
1. **Graphs tab All-Epics view-mode stability (`framework/site_assets/app.js`):**
   - When switching to **All Epics** (`#dagQuickAll`, `#dagEpicSel`, `#hebEpicSel`, `#kgEpicSel`), preserve the user's active view mode instead of silently yanking them into Hyperscale Semantic Zoom Canvas or Macro View.
   - Only auto-select Canvas/Macro on initial unconfigured load when the user has not interacted with the view, and when `all` exceeds `HSC_HYPERSCALE_THRESHOLD` while staying in standard view, render a non-intrusive opt-in suggestion button ("Switch to Hyperscale Canvas / Macro View") rather than hijacking view mode.
2. **Fast Kanban first-load hydration (`framework/cns_site.py` + `framework/site_assets/app.js`):**
   - Add viewer-isolated `GET /api/kanban.json` returning active/non-terminal epics, cards, streams, and queue revisions immediately (`<200ms`, with `ETag`/`304` and `ViewerContext` isolation) without waiting for historical completed-epic DAG/KG/Chronology/Audit/FinOps indexing.
   - On Kanban tab click while `state.progressiveTier !== "full"`, hydrate immediately from `/api/kanban.json` (`progressiveTier = "kanban"`) and paint the board while `/api/snapshot.json` completes silently in the background; eliminate duplicate first-paint re-render thrash from lifecycle loading.

## 4. Zero-Ceremony Onboarding & 60-Second Disposable Repo Trial
- Refresh `README.md`, `QUICKSTART.md`, and all 8 `docs/i18n/README.*.md` + `docs/i18n/QUICKSTART.*.md` front doors to lead with **zero-ceremony background capture -> instant `/recap` + vacation-proof continuity** alongside multi-agent coordination.
- Add a clean **60-Second Disposable Repo Trial** flow (`instructions/DISPOSABLE_60S_TRIAL_PROMPT.md` + inline copyable terminal/prompt snippet for Claude Code, Codex, and Antigravity) so skeptical senior engineers can test `cns init` -> capture 1 decision + 1 task -> `cns recap` -> `cns attention` in a disposable folder and delete it with zero trace.
- Add Handbook `#61` (`docs/handbooks/HUMAN_RECAP_AND_ANTI_YOLO_BRIEFS_HANDBOOK.md`), update `framework/CNS_ASSISTANT_KNOWLEDGE.md`, `framework/cns_control.py`, `docs/CLI_REFERENCE.md`, `docs/DASHBOARD_TOUR.md`, `docs/FAQ.md`, `docs/VERIFICATION.md`, and `docs/handbooks/README.md`.
