# Universal Cloud & Remote Agents Pack (Antigravity Remote, Claude Cloud, Codex Cloud, Cursor Cloud, Copilot Agent, Devin & OpenHands) — Plan

Stages, gates and fixed times only. Work items are cards in `work/`; refer to them by id and keep their detail out of this file. Sequencing is dependency order (`depends_on` on the cards) unless a fixed time below says otherwise.

## Stages

- **Stage 1 (`S1` — Core Security, Adapters, Cloud Brief/Runners & Git/Proof Seams):** Entry = Project Owner approval of Phase 0 Crucible blueprint (`059_001_CLD`, `D-20261220-01`..`05`). Four pairwise-disjoint parallel cards (`S1-01`, `S1-02`, `S1-03`, `S1-04`). Exit = Gate `G1`.
- **Stage 2 (`S2` — 14-Locale Dashboard UX, `$0` Sim-Lab / Real Docker E2E & Full Docs/i18n/Manifest Sync):** Entry = `G1` passed (`S1-01`..`S1-04` done). Three pairwise-disjoint parallel cards (`S2-01`, `S2-02`, `S2-03`). Exit = Gate `G2`.
- **Stage 3 (`S3` — Formal Build, Cross-Seam Hunt, Cold `@verifier`, Gate 5/5B Browser QA & Gate 6 `v2.7.0` Release):** Entry = `G2` passed (`S2-01`..`S2-03` done). Single release gate card (`S3-01`). Exit = Gate `G3`.

## Gates

| Gate | Meaning (exit condition) | Cards |
|---|---|---|
| `G1` | Core `cloud_worker` HTTP MCP + Lean 4 matrices (`0 sorry`), 7-vendor `cns cloud init` + PyYAML-free parity, `PRIV-06` `cns brief --cloud` + `DOC-24` + `CLOUD_DISPATCHED` FinOps, and squash/rebase `cns_proof` + lease helpers verified with green targeted pytest | `S1-01`, `S1-02`, `S1-03`, `S1-04` |
| `G2` | 14-locale RTL Dashboard Copy Cloud Prompt & Settings panel verified (`test_i18n_v110`), `$0` `cns sim-lab --suite cloud` + real clean-Linux Docker/Colima Mode A/B/Contention E2E green, `check_cns_invariants` exit 0, and Handbook + `$0` Assistant + 14 `docs/i18n/` + 14 `2.7.0` manifests synced | `S2-01`, `S2-02`, `S2-03` |
| `G3` | Full Gate 1–5 suite green, Gate 3B Stranger E2E + Sim-Lab green, Gate 5B live upgrade + real 14-locale Browser QA green (`0` console/4xx/5xx errors), Cold Cross-Model `@verifier` PASS (`0 P0/P1/P2`), and Gate 6 release held pending Project Owner push approval | `S3-01` |

## Fixed times (the only times in this plan)

| Item | Time | Rule |
|---|---|---|
