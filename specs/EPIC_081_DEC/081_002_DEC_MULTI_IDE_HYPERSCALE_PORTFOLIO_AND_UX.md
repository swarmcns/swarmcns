# 081_002_DEC — K8s Operator Key Selector, Multi-IDE Safety (`C-01..C-13`), 5.5M-File Hyperscale Perf, Portfolio Auto-Discovery & Dashboard UX v2

**Epic:** `EPIC_081_DEC`
**Privacy Posture:** `public` (`PRIV-06` clean — 100% domain-neutral, zero private or third-party project names).

---

## 1. Kubernetes Operator Key Selector & Opt-In Scoped HTTPS Egress (`DEC-02-04`)

When deploying SwarmCNS on Kubernetes (`framework/cns_deploy.py`, `deploy/charts/swarmcns/`):
1. **Explicit Operator-Selected LLM Keys (`cns deploy init-secrets`):**
   - Add `--llm-env-file <path>`, `--llm-key-file <path>`, and `--llm-key-name <NAME>` (repeatable or comma-separated; standard names such as `GEMINI_API_KEY`, `CAMPAIGNS_LLM_API_KEY`, or operator-supplied uppercase identifier `^[A-Z][A-Z0-9_]{1,63}$`).
   - **Never** silently harvest ambient developer shell environment variables (`os.environ`) during secret generation.
   - Write strictly into the `0o600` out-of-band Secret manifest (or ExternalSecret placeholder reference when `--external-secrets` is set) with zero key echoing to stdout/stderr/logs and zero tracked-Git writes.
2. **Opt-In Scoped HTTPS Egress (`cns deploy k8s --allow-llm-https-egress`):**
   - Default remains strict zero-internet-egress (`allowLlmHttpsEgress: false`).
   - When `--allow-llm-https-egress` is explicitly passed, render a NetworkPolicy rule adding TCP `443` egress **ONLY** to `cns-mcp` and `campaigns-steward` pods, keeping `enclaves-custodian` and `postgres` strictly zero-internet-egress.
   - Validate these invariants in `cns deploy validate` and K8s gate tests.

---

## 2. Multi-IDE Safety, Self-Trust & Codex Activation Matrix (`DEC-03-01`)

Verified across all supported IDE/client targets (`antigravity`, `claude`, `codex`, `cursor`, `windsurf`, `cline`, `roo`, `opencode`, `zed`, `herdr`, `cli`):

1. **`C-01` (P0 Safety — Prevent `CLAUDE.md` Shadowing `AGENTS.md`):**
   - When `scripts/install_plugin.py --target claude --repo <project>` creates `CLAUDE.md` in a repo that has `AGENTS.md`, ALWAYS place `@AGENTS.md` on line 1.
   - If `CLAUDE.md` already exists, preserve existing rules and warn if `@AGENTS.md` is missing when `AGENTS.md` exists.
   - Add a `cns doctor` and `cns check-rules` diagnostic when `CLAUDE.md` shadows `AGENTS.md` without `@AGENTS.md`. Sweep all other IDE targets so plugin installs never shadow repo `AGENTS.md`.
2. **`C-02` (High — Self-Trusted MCP Configs & Visible Add-On Refusal):**
   - In `framework/cns_trust.py`, recognize repository MCP config entries (`.mcp.json`, `.codex/config.toml`, etc.) that invoke the verified trusted `~/.cns/bin/cns` binary (or a verified repo wrapper `tool_path` delegating directly to `~/.cns/bin/cns`) with valid `--repo` and a known profile as `trusted_self_mcp` instead of `critical_failed`. Keep unknown binaries/wrappers `critical_failed`.
   - Whenever SPI add-ons are refused by the extension gate, explicitly surface `addons_refused` count and reason in `cns_overview`, `cns doctor`, and MCP server diagnostics.
3. **`C-03` & `DOC-04` (High — Active vs Archived Build Manifest Separation & Accurate Path):**
   - Separate active build manifests (repo root / active packages + `lake-manifest.json` SHA pinning check) from archived/evidence copies (`specs/**/archive/`, `specs/**/evidence/`, `reports/`).
   - Active unpinned manifests report the exact `lakefile` path (never a nonexistent `cns/` path or "reinstall the framework") and advise pinning the commit/lockfile.
   - Archived/evidence copies are grouped and deduplicated by `(package, ref)` as non-blocking archival findings that do not refuse trusted local SPI add-ons.
4. **`C-06` (Medium — Thin-Repo & Non-Interactive Shell Skill Resolution):**
   - Update bundled skills and commands across all IDE targets (`plugins/`, `instructions/`) to resolve the CLI in order: (1) configured repo `tool_path` wrapper if present, (2) explicit `~/.cns/bin/cns`, (3) vendored `python3 cns/epic.py`, (4) legacy `python3 eos/epic.py` (with `_eos/` dual-read note, never falsely prompting to install when `~/.cns/bin/cns` exists).
   - Keep `plugins/antigravity-swarmcns/rules/AGENTS.md` strictly `< 3,000` bytes.
5. **`C-07`, `C-08`, `C-09` & Activation Matrix (`install_plugin.py`, `install_global.py`, `cns_mcp.py`):**
   - Point Claude MCP guidance to `.mcp.json` / `~/.claude.json` / `claude mcp add` (not `settings.json` `mcpServers`, `C-07`).
   - Install `skills/` only for Claude (no duplicate `commands/` shadowed by skills, `C-08`); keep `commands/` for clients that consume them.
   - Standardize generated MCP server name to `swarmcns` with `--repo <project>` and default `readonly` profile unless `--profile` is explicitly requested (`C-09`).
   - Detect existing project-scoped MCP registrations before suggesting global appends.
   - Report a 5-part Activation Matrix (`files_installed`, `mcp_registered`, `rules_wired`, `skills_discoverable`, `privilege_profile`) with explicit `"missing_optional_bundle"` and `"installed_not_activated"` states.
6. **`C-10`, `C-11`, `C-12`, `C-13` & Client-Scoped Rule Provenance (`RL-10`/`RL-12a`):**
   - **`C-10`:** Update `specs/CNS_HOME.md` template in `cns_init.py` to pass `--epic` AND accept `--id` as a backward-compatible fallback when `--epic` is omitted in `init-epic`.
   - **`C-11`:** Fix `upgrade-check` to print `~/.cns/bin/cns update` (or exact global installer path) on `runtime: cli` repos and exact SwarmCNS command on `vendored` repos (zero stale `/path/to/eos/...` placeholders).
   - **`C-12`:** Make `cns doctor` strictly zero-write on disk (never create `.cns-local/last_seen_eos_version.json` during `doctor`).
   - **`C-13`:** When `cns check-rules` scans 0 epics because epics are gitignored, surface `epics_scanned: 0 (N gitignored epics skipped; pass --include-ignored-epics to scan)` explicitly.
   - **`RL-10`/`RL-12a`:** Track client provenance (`antigravity`, `claude`, `codex`, `cursor`, `windsurf`, `repo_shared`) on every scanned rule in `framework/cns_rules_lint.py`; scope `--client <ide>` checks to rules loaded by that client + `repo_shared`.
7. **Smart Repo-Characteristic Auto-Diagnosis & Pre-Purpose Upgrade Advisor (`diagnose_repo_setup()`):**
   - Fast (`< 200 ms` shallow) `diagnose_repo_setup()` wired into `cns init`, `cns onboard` (`--refresh` for older pre-purpose repos), and `cns doctor`:
     - Auto-detects repo characteristics: brownfield vs greenfield, domain signals (`*.lean`/`*.tex` -> `research`, app/CI -> `coding`, ops), scale tier, existing `AGENTS.md`/`CLAUDE.md`/wrappers, and installed IDEs on host lacking bundle/MCP activation.
     - Auto-applies 100% safe internal mechanics (`tree_index`/FTS5, `.lake`/archive pruning, `@AGENTS.md` non-shadowing) with zero user tuning, while presenting ONLY genuine policy choices (purpose, privacy posture, `push_policy` defaulting conservative `no_push` on private/research signals, and IDE `readonly` MCP wiring) as a 1-screen Recommended Profile (`--dry-run` preview on pre-purpose repos, never mutating existing configs silently).
8. **Cross-IDE Rule Budget & Eviction Guard (`cns check-rules`, `cns doctor`, `plugins/`):**
   - Tighten SwarmCNS's always-on plugin/repo pointer kernel to `<= 2,500` chars (~600 tokens), pushing deep procedures to on-demand skills.
   - Ensure hard safety rules (`no_push`, `card_guard`, `PRIV-06`, `owns_paths`) remain mechanically enforced in CLI/MCP even if an IDE truncates always-on rules.
   - Add per-IDE truncation/eviction budget checks to `cns check-rules` and `cns doctor`: Codex (`32,768` bytes combined global+repo `AGENTS.md`), Windsurf (`6,000` chars/file & `12,000` chars total), Claude Code (`@AGENTS.md` import + `40,000` chars), Cursor (always-on `.mdc`), and Antigravity (`16k` tokens), warning whenever combined global+repo rules risk eviction in a detected IDE.

---

## 3. 5.5M-File Hyperscale Performance & Persistent SQLite/FTS5 Index (`DEC-04-01`)

100% pure Python stdlib (`os.scandir`, `sqlite3` WAL + `FTS5`) with zero mandatory external binaries:

1. **Canonical Top-Down Pruned Walker (`COMMON_SCAN_SKIP_DIRS`):**
   - Centralize one skip-directory set across `cns_board`, `cns_mcp`, `cns_trust`, `cns_mandates`, `cns_privacy`, `cns_rules_lint`, `streams`, `knowledge`, `cns_doctor`, and `cns_site`:
     `{".git", ".lake", "lake-packages", ".elan", "build", "node_modules", ".venv", "venv", "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".tox", "target", "dist", ".next", ".nuxt", ".turbo", ".cache", ".cns-worktrees", ".eos-worktrees"}`.
   - Prune top-down inside `os.scandir` / `os.walk(topdown=True)` (`dirs[:] = ...`) — never `Path.rglob(...)` with post-filtering.
   - Operational queries (`tools/list`, `cns_overview`, `cns_board_snapshot`, `cns_ready`, `cns_search`, `cns_recap`) also prune `evidence`, `archive`, `archived`, `reports`, `artifacts`, `snapshots` subtrees beneath epics unless `include_evidence=True`.
   - When `epic=<EPIC_ID>` is passed to `cns_overview` (or epic-scoped tools), resolve that epic directory in `O(1)` without scanning sibling epics.
   - **Brownfield / Retrofit Coexistence Invariant (First-Class):** Most real-world adopters retrofit SwarmCNS onto pre-existing repositories with large host `specs/`, `archive/`, `.lake/` builds, custom `AGENTS.md`/`.cursor` rules, custom CLI wrappers, and custom `.gitignore` exclusions. The tree indexer, installer, `cns doctor`, and `cns check-rules` MUST anchor epic scans strictly on directories containing `_cns/` or `_eos/` (never treating arbitrary pre-existing host `specs/` subtrees as CNS epics), preserve pre-existing `AGENTS.md`/`CLAUDE.md`/`.gitignore`/wrappers non-destructively, and verify this with a permanent Brownfield Retrofit E2E/Sim-Lab test starting from a pre-populated brownfield repository.
2. **Request-Scoped Memoization + Persistent Incremental SQLite Tree & FTS5 Index (`.cns-local/tree_index.sqlite`, `0o600`, WAL):**
   - Share a single request-scoped structural snapshot across trust, mandates, privacy, streams, and overview (`<= 1` full scan on cold cache, `0` full walks on warm cache).
   - Persist `(rel_path, mtime_ns)` + parsed card/spec/decision headers + scope-partitioned FTS5 tables (`fts_public`, `fts_private`) in `.cns-local/tree_index.sqlite` so incremental refreshes re-read only changed directories while evaluating `ViewerContext`/`PRIV-06` fail-closed on every read (and invalidating immediately on posture/ACL/config mtime changes).
   - Ensure strictly read-only operations against read-only or external repos do not mutate tracked files (and tolerate read-only filesystems gracefully by falling back to in-memory cache).
3. **Sub-300ms `tools/list` (`C-05` Fix):**
   - Cache `verify_repo` / extension-gate verdict keyed by `(trust_anchor_sha256, active_manifest_mtimes)` so `tools/list` runs `_scan_lean_traps` at most once on active root/package manifests and completes in `< 300 ms`.
4. **Batched Resumable Semantic Recall (`framework/cns_recall.py`, `framework/cns_mcp.py`):**
   - Keep the `2 MiB` HTTP response safety cap.
   - Chunk `/api/embed` into bounded micro-batches (`<= 32` inputs, estimated response `<= 512 KiB`), auto-halving batch size on oversize or timeout, committing each batch immediately to `recall_index.sqlite` (resumable), windowing chunks beyond `4,000` chars so matches past char `4,000` are indexed, reporting `vector_coverage_pct` and lexical fallback status, and preferring `.cns-local/recall.yaml` (with `.eos-local/recall.yaml` fallback).

---

## 4. Portfolio Auto-Discovery, Persistent Focus Bar & Dashboard UX/Perf Overhaul (`DEC-05-01`)

1. **Automatic Local Portfolio Discovery & Passive Update/Controller Sensing:**
   - Running `cns` CLI or `cns mcp serve` auto-registers the repo and live session metadata (`ide_client`, `chat_title`, `session_id`, `workstream`) into `~/.cns/portfolio.yaml` and `<repo>/.cns-board/ambient.json` (opt-out via `portfolio.discoverable: false`), strictly excluding temp/disposable paths (`/tmp`, `/private/tmp`, `/var/folders`, `pytest-of-*`, `scratch/`).
   - Add `cns portfolio scan [root]` (shallow 2–3 level pruned scan) to discover dormant SwarmCNS / legacy-EOS repos and group the Dashboard chooser into **Active Projects** vs **Dormant / Research Projects**.
   - Support passive zero-network reading of `~/.cns/latest_installed_version.json` (upgrade banner for vendored repos without mutating tracked files) and neutral `~/.cns/controller_hub.json` (optional local controller discovery).
2. **Strict Persistent Focus Bar Across ALL Dashboard Tabs:**
   - Selecting a repo (and optional epic/workstream/chat sub-focus) applies uniformly across every tab (`Overview`, `Board & Swarms`, `Kanban`, `Epics & Specs`, `Graphs`, `Audit & Rules`, `Chronology`, `FinOps`, `Orchestration`, `Recap`), persisted per browser tab (`URL` + `sessionStorage`) with an unmistakable **`Focused on: <Repo> [· <Epic/Chat>]`** pill and 1-click `×` clear on every tab. Zero cross-repo bleed.
3. **Allowlisted Local IDE Focus (`POST /api/local/focus-ide`) + URI Deep-Links:**
   - On localhost `--writable` Dashboards (`127.0.0.1`), add a CSRF-protected, strictly allowlisted `POST /api/local/focus-ide` endpoint (allowlisted IDE names only: `Antigravity`, `Claude`, `Codex`, `Cursor`, `Windsurf`, `Terminal`, `iTerm`; verified existing repo path; zero arbitrary command execution) plus native URI scheme links (`cursor://file/...`, `vscode://file/...`) where applicable.
4. **Bundled Dashboard UX & Performance Fixes:**
   - **Kanban Duplicate Pill:** Deduplicate `'Paused (On Hold)'` pill on Kanban cards (remove redundant `.k-card-meta` footer pill when header pill is present) + DOM test.
   - **Sub-200ms `overview.json` + Universal Loading Skeletons:** Eliminate synchronous cold rebuild on `overview.json` (`< 200 ms` SQLite/cache fast-path + background stale-while-revalidate + portfolio `/api/repos/<slug>/kanban.json` parity + lazy-load heavy graphs/chronology), and show visible loading spinners/skeletons across EVERY tab (`overview`, `board`, `mission`, `module`, `ext-*`, `kanban`, `epics`, `graphs`, `audit`, `chronology`, `finops`, `recap`), repo switch, and async panel.
   - **Recap UX v2 (`INB-20270101-004` + All Addenda):**
     - Clickable Goal/Epic, Decision (`D-*`), Open Question/Risk, and Frontier card IDs drilling directly into Epic/Spec/Decision/Card inspectors.
     - Upgrade Section 4 to auto-populated **Specs, Artifacts & Swarms** (clickable epics/specs written, key artifacts/handbooks/evidence, swarms launched/running, plus compact expandable commit/file summary).
     - Deterministic title & runtime-badge fallback chain (never a bare UUID as primary headline): (1) IDE chat -> **Full Chat Name** + IDE pill (`Antigravity`/`Claude Code`/`Cursor`/`Codex`/`Windsurf`) + explicit Swarm badge + worker count + compact 1-click-copy monospace Session ID; (2) CLI -> Agent/Handle + Active Card/Epic + `'CLI'` pill + copyable Session/PID; (3) Headless/Autopilot/MCP Bot/CI -> Runner name + Active Epic + runtime pill + copyable Run/Session ID; (4) Idle Epic -> Epic Title + `'Idle'`/`'Sentinel'` pill.
     - Clickable Workstream/Epic provenance pill in Recap header & Active Workstreams Strip cards; deduplicated session/epic tiles; epic-scoped Key Decisions & session recaps (no generic INBOX fallback).
     - **Actionable Recap Chat:** 1-click confirmed Action Proposal cards (CSRF + `--writable` + `cns_action_policy` audited, never silent execution): standalone Core default posts high-priority owner directive on `.cns-board/` if a live owner/swarm exists, or files a durable card/intake drop + 1-click copyable IDE chat prompt if idle/new; safe local controls via existing Dashboard APIs; plus optional neutral SPI v1.5 `route_recap_action` hook so an enrolled external controller can intercept confirmed actions.
   - **Graphs Hyperscale Macro/Meso/Micro & Pan/Zoom Fix (`INB-20270101-005`):**
     - Smooth pan (drag) + zoom (mouse-wheel + `+/-`/`Fit`/`Reset` buttons) on Knowledge Graph / Hyperscale canvas.
     - Clear Scope Breadcrumb + Active-Epic / Node Focus selector defaulting to the active epic (never silently grabbing `allNodes[0]` / `INBOX`).
     - Fix Zoom 1 (Meso) to cluster by real Epics/Workstreams (not 3 type circles `epic`/`card`/`spec`) and stop truncating Macro cluster labels.
     - Replace colliding single-ring Micro layout with a collision-free multi-ring / force-spaced layout expanding canvas dynamically with readable decluttered labels + hover tooltips.
   - **14-Locale i18n & Docs Sync:** Zero hardcoded English strings in `app.js`/`index.html`; native translations across all 14 locales in `framework/site_assets/i18n/`; Handbook `#62` (`docs/handbooks/CALIBRATED_DECISIONS_SPI_HANDBOOK.md`), `framework/CNS_ASSISTANT_KNOWLEDGE.md`, and count-ratchet sync.
