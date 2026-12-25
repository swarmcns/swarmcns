# EPIC_062_CAR — Master Orchestration: SwarmCNS™ v2.8.0 Repo-as-Carrier (Thin-Repo Default, Auto `refs/cns/*` Sync & `cns join`)

> **Live execution state, cards, decisions, and verification receipts live exclusively in [`_cns/STATE.md`](_cns/STATE.md), [`_cns/EPIC.md`](_cns/EPIC.md), [`_cns/DECISIONS.md`](_cns/DECISIONS.md), and [`_cns/work/`](_cns/work/).**

## Plain-English Theme

Make any Git repository a zero-bloat, consent-first carrier for multi-machine AI swarms: `cns init` drops `<80` lines of Apache-2.0/user-owned declarative files (zero vendored Python), `cns claim` / `release` / `board` automatically sync `refs/cns/*` across laptops and IDEs with fork read-only fallback, and `cns join` connects any newly cloned teammate in one zero-diff command — while keeping 100% of SwarmCNS's full scope and `--vendor` air-gapped compatibility intact.

## Child Specifications

- [`062_001_CAR_THIN_REPO_AND_SWARM_JOIN.md`](062_001_CAR_THIN_REPO_AND_SWARM_JOIN.md) — Crucible-hardened architecture, security/privacy gates (`RefSyncPrivacyGateMatrix` #86, `JoinConsentGateMatrix` #87, `CnsRemoteCasLease.tla` clock-skew grace), cross-machine `refs/cns/*` protocol, `cns join` UX, Thin-Repo ecosystem resolution, 3-clone real-remote E2E contract, and full docs/14-language sync plan.

## Stage Map

- **Stage S1 (Core Runtime, Git-Ref Sync, Formal Security & `cns join`):**
  - `S1-01` — Thin-Repo Default (`runtime: cli`), Repo-Scoped `load_config()`, `min_cns_version` Skew Guard & Launcher `sys.path` Hardening
  - `S1-02` — Cross-Machine `refs/cns/*` CAS Lease & Board Sync, Cross-Card `owns_paths` Collision Refusal, Fork Read-Only Fallback & TLA+ Skew Guard
  - `S1-03` — Zero-Trust Thin-Repo Security, `PRIV-06` Ref-Sync Gate, Untrusted Fencing, `RL-11` & Lean 4 Modules `#86`–`#87`
  - `S1-04` — Consent-First Zero-Diff `cns join`, `epic.py` Auto-Sync / `board tail` Wiring & Thin-Repo Ecosystem Resolution (`doctor`, `site`, `control`, `cloud`, `service`, `actions/cns-proof-check`)
- **Stage S2 (Real-Remote Verification & Full Docs/14-Language Sync):**
  - `S2-01` — Permanent 3-Clone Bare-Remote E2E Suite (`tests/test_v280_thin_repo_and_join_e2e.py`) & Real-Scale Disposable Twin-Clone Verification
  - `S2-02` — Dedicated Handbook, Full-Scope `README.md` / `QUICKSTART.md` / 14 `docs/i18n/` Sync, Assistant Knowledge, `$0` Chat Assistant & 14 Version Manifests (`2.8.0`)
- **Stage S3 (Gates 1–5 & Cold Cross-Model Verification):**
  - `S3-01` — Full Gate 1–5 Suite, Gate 5B Live Upgrade & Browser QA, and Cold Cross-Model `@verifier` PASS (`0 P0 / 0 P1 / 0 P2`)
