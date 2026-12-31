# 076_000_MSA — Master Orchestration: Autopilot Micro-Swarm, Scale Advisor, Core SPI v1.4, Hub v1.3 Schema & Reactive Watch (v2.18.0)

**Epic:** `EPIC_076_MSA` (`specs/EPIC_076_MSA`)
**Target Release:** `v2.18.0` (pause at Gate 5B for Project Owner Go before Gate 6)
**Baseline:** `v2.17.0` (`7781dcb9`)

## Executive Summary

`EPIC_076_MSA` closes the operational loop on `v2.17.0`'s micro-swarm, declarative communication topology, and replica prefix-cache affinity foundations while folding three neutral Fair-Source Core improvements into one clean release train:

1. **Zero-Cost Scale & Workload Advisor (`S1-01`):** Pure offline read-only thresholds surfaced through `cns hints`, `cns next`, `cns doctor` (`DOC-25` info advisory), and progressive Dashboard banners (dismissible, zero network calls, zero noise below thresholds).
2. **Opt-In Autopilot Micro-Swarm Step Routing (`S1-02`):** Bounded `micro_swarm` step routing in `framework/cns_autopilot_kernel.py` and `modules/autopilot/autopilot.py` strictly gated by `$0` dry-run default, atomic spend reservation, `S5` `<untrusted_micro_swarm>` quarantine, `PRIV-06` remote scope clamping, kill-switch preemption, `ActionPolicy` approvals, and zero direct write/claim/mutation authority.
3. **Neutral Core SPI `v1.4-min` (`S1-03`):** Pinned out-of-repo non-symlink Python `>= 3.10` in `~/.cns/runtime.json` (`0o600`), `runtime_python` + `extension_diagnostics` in `cns doctor` and `/api/portfolio`, 4 SPI `v1.3` context/`read_post`/hard-locked-CSRF fixes, and `scope='portfolio'` tabs + `/api/portfolio/ext/<plugin>/*` dispatch with domain-separated `portfolio_csrf_token` and per-repo trust quarantine.
4. **Hub `v1.3` Schema Mirror (`S1-04`):** Optional `topology_preset` and `micro_swarm_rubric` mirrored into `docs/schemas/hub-protocol-v1.schema.json`, `framework/cns_hub.py`, and `cns join --hub` scaffolding.
5. **Native Reactive Repo Subloop (`S1-05`):** OS file-event (`kqueue`/`inotify` + fallback) `cns board watch --wake-on-message` with `board_watcher_active` presence heartbeat, optional safe `--on-message` hook, deterministic Pre-Push / `cns ship-check` Unread-HOLD Barrier (exit code `12`), and neutral shipped agent rule/skill updates.

## Architecture Spec

- [076_001_MSA_CRUCIBLE_AND_ARCHITECTURE.md](076_001_MSA_CRUCIBLE_AND_ARCHITECTURE.md)

## Execution Waves & DAG

- **Wave 1 (Parallel Core Implementation — Disjoint `owns_paths`):**
  - `S1-01` — Zero-Cost Scale & Workload Advisor (`cns_scale_advisor.py`, `cns_init.py`, `cns_doctor.py`, `epic.py`)
  - `S1-02` — Opt-In Autopilot Micro-Swarm Step Routing (`cns_autopilot_kernel.py`, `modules/autopilot/autopilot.py`)
  - `S1-03` — Neutral Core SPI `v1.4-min` (`install_global.py`, `cns_extensions.py`, `cns_site.py`, `cns_doctor.py`)
  - `S1-04` — Hub `v1.3` Manifest Schema Mirror & `cns join --hub` (`hub-protocol-v1.schema.json`, `cns_hub.py`, `cns_join.py`)
  - `S1-05` — Native Reactive Board Watcher, Ship-Check Unread-HOLD Barrier & Shipped Rules (`cns_board.py`, `epic.py`, shipped rules/skills)
- **Wave 2 (Formal Verification, UI & Docs):**
  - `S2-01` (`depends_on: [S1-01, S1-02, S1-03, S1-05]`) — Code-Generated Lean 4 Matrices (`#120`–`#122` + updated `PortfolioHttpGateMatrix` & `SpiPluginMonotonicGateMatrix`), Paired TLA+/TLC (`#26` `CnsAutopilotMicroSwarmDispatch.tla`), `$0` Sim-Lab Scenarios & AST Ratchets
  - `S2-02` (`depends_on: [S1-01, S1-03]`) — Dashboard UI (Scale Advisor Banner + Portfolio Tabs/Diagnostics, 14 Locales + RTL + Tier-0 Hidden)
  - `S2-03` (`depends_on: [S1-01, S1-02, S1-03, S1-04, S1-05, S2-01, S2-02]`) — Full Docs, Assistant Knowledge, Handbooks, 14 `docs/i18n/` Front Doors & `v2.18.0` Manifest Sync
- **Wave 3 (Release Verification & Gate 5B QA):**
  - `S3-01` (`depends_on: [S2-01, S2-02, S2-03]`) — Multi-Plane Cross-Seam Bug Hunt, Full Parallel Pytest, Cold Cross-Model `@verifier` (`Gemini Carbon (Medium)`) `PASS (0 P0, 0 P1, 0 P2)`, Gate 5B Live Upgrade + Browser QA (`18765`–`18779`) & Handoff

Live card statuses and verification receipts live exclusively in `_cns/STATE.md` and `_cns/work/*.md`.
