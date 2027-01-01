# EPIC_080_RCP — Master Orchestration: Universal Human `/recap`, Anti-YOLO Briefs, Cross-Session Finder & Zero-Ceremony Onboarding

- **Epic ID:** `EPIC_080_RCP`
- **Architecture Spec:** [080_001_RCP_HUMAN_RECAP_AND_ANTI_YOLO_BRIEFS.md](080_001_RCP_HUMAN_RECAP_AND_ANTI_YOLO_BRIEFS.md)
- **Live Execution State:** `_cns/STATE.md` and `_cns/work/*.md` (never duplicated here)
- **Version Policy:** Keeps `CNS_VERSION = "2.19.1"` (ATC sequences release tagging and fleet rollout after active tracks merge).

## Goal
Make SwarmCNS immediately valuable to solo and team engineers within 60 seconds — delivering a `<15s` scannable human `/recap` across CLI, MCP, IDE skill, and Dashboard; Anti-YOLO decision context briefs with deterministic Policy & Security Blast-Radius flags and automatic stale `FO-*` follow-on cleanup; a focused Active Workstreams strip with fast local FTS5 cross-session search; fixes for live Graphs All-Epics and Kanban first-load hydration UX snags; and a zero-ceremony 60-second disposable-repo trial flow — backed by live-exported Lean 4 `#130`, `$0` Sim-Lab `#33`, 14-locale i18n, Handbook `#61`, real-browser Visual QA, and Cold Cross-Model `@verifier` PASS.

## Execution Waves & Ownership Map

| Wave | Card | Owner Scope | Depends On |
| :--- | :--- | :--- | :--- |
| Wave 1 | `S1-01` | `framework/cns_recap.py`, `/recap` IDE skills (`cns-recap/SKILL.md`), `tests/test_v220_recap_and_workstreams.py` | — |
| Wave 1 | `S1-02` | `framework/cns_attention.py` (Anti-YOLO briefs, blast-radius flags, custom 3rd-option path, unlinked shipped `FO-*` flush incl. `FO-20261230-002`), `tests/test_v220_anti_yolo_briefs.py` | — |
| Wave 1 | `S1-03` | `framework/cns_recall.py` (privacy-partitioned FTS5 `session_fts_public`/`session_fts_private`, `find_sessions()`), `tests/test_v220_session_finder.py` | — |
| Wave 2 | `S2-01` | `framework/epic.py`, `framework/cns_mcp.py` (`cns_recap`, `97` tools, `core=20` frozen), `framework/cns_site.py` (`/api/recap`, `/api/workstreams`, `/api/sessions/find`, `/api/kanban.json`), MCP count tests, `tests/test_v220_recap_cli_mcp_http.py` | `S1-01`, `S1-02`, `S1-03` |
| Wave 2 | `S2-02` | `framework/site_assets/{index.html,app.js,styles.css}`, `framework/site_assets/i18n/*.json` (14 locales, RTL-safe), `tests/test_v220_recap_dashboard_ui.py` | `S1-01`, `S1-02`, `S1-03` |
| Wave 2 | `S2-03` | Lean 4 `#130` (`RecapAndBriefGateMatrix.lean`), `scripts/export_cns_tables_to_lean.py`, Sim-Lab `#33` (`framework/cns_sim.py`), AST ratchet (`scripts/check_cns_invariants.py`), `README.md`, `QUICKSTART.md`, 8× `docs/i18n/`, `instructions/DISPOSABLE_60S_TRIAL_PROMPT.md`, Handbook `#61`, `CNS_ASSISTANT_KNOWLEDGE.md`, `cns_control.py`, docs/FAQ/CLI/Tour/Verification, `tests/test_v220_recap_formal_and_sim.py` | `S1-01`, `S1-02`, `S1-03` |
| Wave 3 | `S3-01` | Cross-Seam Bug Hunt (3 planes), Visual QA on `127.0.0.1:18767`, `FO-20261230-002` repo flush, Cold Cross-Model `@verifier` (`Gemini Carbon (Medium)`), `ship-check --strict`, push, CI green, ATC handoff & `epic_080_rcp_done` sentinel | `S2-01`, `S2-02`, `S2-03` |

## Exit Gates
1. `python3 -O scripts/export_cns_tables_to_lean.py --check` and `lake build` (`130` Lean 4 modules, `0 sorry`, `0 axiom`).
2. `cns sim-lab --suite all` (`33/33` scenarios PASS at `$0`).
3. `scripts/check_cns_invariants.py` + `tests/test_i18n_v110.py` + full pytest suite green.
4. Real-browser Visual QA on `127.0.0.1:18767` (light & dark themes, 0 console/4xx/5xx errors).
5. Cold Cross-Model `@verifier` (`Gemini Carbon (Medium)`) `VERDICT: PASS (0 P0, 0 P1, 0 P2)`.
6. `python3 framework/epic.py ship-check --strict --json`, clean push to `origin/main`, GitHub Actions CI green, `--kind handoff` posted to both `/Users/nova/swarmcns/.cns-board/` and `/Users/nova/nova-repos-ATC/.cns-board/`, and `epic_080_rcp_done` set `READY --ci-green --broadcast`.
