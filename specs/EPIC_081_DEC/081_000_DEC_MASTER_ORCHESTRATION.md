# 081_000_DEC — Master Orchestration: Calibrated Decisions SPI v1.5, Multi-IDE Safety, Hyperscale Perf & Dashboard UX

**Epic:** `EPIC_081_DEC`
**Privacy Posture:** `public` (`PRIV-06` strictly enforced — zero private, commercial, or proprietary repo/project names in tracked files).
**Child Specs:**
- `081_001_DEC_CALIBRATED_DECISIONS_CRUCIBLE_AND_SPI.md` — Calibrated Decisions SPI v1.5, 3,072-state `evaluate_decision_gate()` & `DecisionGateMatrix.lean`, Wave 1–2 Core seams (`C1`–`C7`), Shadow-Mode Graduation, and `$0` Sim-Lab `--suite decisions`.
- `081_002_DEC_MULTI_IDE_HYPERSCALE_PORTFOLIO_AND_UX.md` — K8s operator-selected LLM key & scoped `:443` egress, Multi-IDE Safety & Self-Trust (`C-01..C-13` + Codex Activation Matrix + client-scoped `RL-10`/`RL-12a`), 5.5M-File Hyperscale SQLite/FTS5 Tree Index + batched resumable semantic recall, Portfolio Auto-Discovery + strict persistent Focus Bar + allowlisted IDE foregrounding, Kanban duplicate pill fix, `<200ms` `overview.json` + all-tab loading skeletons, Recap UX v2, and Graphs Hyperscale pan/zoom/layout overhaul.

## Execution Waves (Live State Lives in `_cns/STATE.md` & `_cns/work/*.md`)

- **Wave A (Decisions SPI + K8s Key/Egress):** `DEC-00-01` -> `DEC-01-01` -> `DEC-01-02` -> `DEC-01-03` -> (`DEC-02-01` || `DEC-02-02`) -> `DEC-02-03`; parallel `DEC-02-04` (K8s key selector & scoped `:443` egress).
- **Wave B (Multi-IDE Safety & Self-Trust):** `DEC-03-01` (`C-01..C-13`, Codex Activation Matrix, client-scoped rule provenance, bundled skills/commands).
- **Wave C (5.5M-File Hyperscale Perf & FTS5):** `DEC-04-01` (canonical top-down `os.scandir` skip set, evidence/archive pruning, `O(1)` `--epic`, persistent `.cns-local/tree_index.sqlite` + FTS5, `<300ms` `tools/list`, batched resumable `cns_recall`).
- **Wave D (Portfolio, Persistent Focus, Dashboard UX/Perf & Sync):** `DEC-05-01` (Portfolio Auto-Discovery & `cns portfolio scan`, persistent Focus Bar, `POST /api/local/focus-ide`, Kanban duplicate pill, `<200ms` `overview.json` + all-tab skeletons, Recap UX v2 + SPI v1.5 `route_recap_action`, Graphs pan/zoom/layout, 14-locale i18n, docs/handbooks/count-ratchet sync).

## Mandatory Exit Gates
1. Full repository pytest suite green across all test files.
2. Live-exported Lean 4 (`DecisionGateMatrix.lean`, `lake build`, `python3 -O scripts/export_cns_tables_to_lean.py --check`, `0 sorry`/`0 axiom`), TLA+/TLC, and `$0` Sim-Lab (including `--suite decisions`).
3. `cns check-privacy --strict`, `cns check-rules --strict`, `cns validate --strict`, and `scripts/check_cns_invariants.py`.
4. Multi-plane Cross-Seam Bug Hunt (0 unresolved P0/P1/P2), real-browser QA on localhost Dashboard, and Cold Cross-Model `@verifier` (`Gemini Carbon (Medium)`) `VERDICT: PASS (0 P0, 0 P1, 0 P2)`.
