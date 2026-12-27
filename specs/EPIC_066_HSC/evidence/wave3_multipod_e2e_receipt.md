# EPIC 066 Core Wave 3 (`v2.12.0` Multi-Pod + `S5-08` Hub `$200/mo` Guards) E2E & Verification Receipt

- **Date (ET):** 2026-12-27 03:11 ET
- **Cards Covered:** `S5-01`, `S5-02`, `S5-03`, `S5-04`, `S5-08`
- **Authorizing Decisions:** `D-20261226-04`, `D-20261226-06`, `D-20261226-07`
- **Prior Receipts:** `specs/EPIC_066_HSC/evidence/core_wave2_verification_receipt.md`, `specs/EPIC_066_HSC/evidence/wave3_companion_heats_receipt.md`, `specs/EPIC_066_HSC/evidence/wave4a_verification_receipt.md`
- **Release Posture:** **LOCAL ONLY — ZERO pushes, tags, remote D1 migrations, or Worker deploys (all held for Wave 4b `S5-07` + `S5-09`)**

---

## 1. Live Multi-Container / Multi-Pod Colima Docker E2E Proof (`S5-04`)

Executed across **3 independent Linux containers (`pod-alpha`, `pod-beta`, `pod-gamma`)** under Colima Docker (`29.5.2`, image `cns-cloud-e2e:3.12-git`, **`git version 2.47.3`**) sharing a mounted bare Git mirror volume (`/mirror/repo.git`) and read-only `/swarmcns` framework mount:

| E2E Stage | Container(s) | Verified Result |
|---|---|---|
| **1. Bare Mirror + `reftable` + Indexes** | `cns-init` (`0.636s`) | `init_pod_mirror(..., prefer_reftable=True)` -> **`ref_format: "reftable"`** (`git_supports_reftable: true`, `loose_ref_count: 0`, `commit_graph_ok: true`, `midx_ok: true`, `healthy: true`) |
| **2. Cross-Container `GitRefLeaseProvider` CAS Fencing** | `pod-alpha`, `pod-beta`, `pod-gamma` (`2.626s` total) | `pod-alpha` acquires `EPIC_E2E/ThmMain` (`fencing_token: 1`) -> `pod-beta` blocked with `LeaseConflictError` -> `pod-alpha` renews & releases -> `pod-beta` re-acquires monotonic **`fencing_token: 2`** |
| **3. Cross-Pod Shared Cortex Delta Sync, Lean `race:2` Cancel & `PRIV-06`** | `pod-beta`, `pod-gamma`, `pod-alpha` (`2.662s` total) | `pod-beta` opens `race:2` on `subgoal:lean/ThmMain` + publishes `DEAD_END` -> `pod-gamma` pulls into local Hebbian recall (`recall_dead_ends: 1`) in 1 wave; `pod-alpha` publishes `PROVED(subgoal:lean/ThmMain)` + a `local_private` fact -> `pod-beta` pulls in **`0.768s` sync lag**, gets `recall_proved: 1`, **auto-supersedes its competing `race:2` lease (`superseded_leases: 1`)**, and **`cortex_priv_leak: false`** |
| **4. Cross-Container `GitRefBoardTransport` + `PRIV-06`** | `pod-beta` -> `pod-gamma` | Public board message synced across containers (`board_msgs: 1`); `local_private` message strictly excluded (**`board_priv_leak: false`**) |
| **5. Tiered `Squad -> Area -> main` Merge Train (`O(log B)` Bisect) & Fleet Registry** | `pod-alpha` (`0.716s`) | `run_tiered_merge_train` landed green `lemma_a.lean` & `lemma_c.lean` onto `refs/heads/main` while isolating and bouncing `lemma_bad.lean`; `list_fleet_pods` reported `fleet_enabled: true`, `total_pods: 3`, `total_agents: 355` |

---

## 2. Live Real-Browser `@2x` Visual QA (`S5-02` Multi-Pod Fleet Heatmap)

Verified live against `http://127.0.0.1:18771/` (`--exclude-private --writable`, `1440×900`) on a public-safe 3-pod synthetic Tier-2 fixture (`pod-alpha` green `4.2s` lag / `reftable`, `pod-beta` amber `48.5s` lag / `reftable`, `pod-gamma` red `154.0s` lag / `files` upgrade hint):

- **Light Mode (`1440×900`):** PASS — 3 side-by-side pod heatmap cards with color-coded borders, load bars, lag/mirror pills, and scoped controls (`0` clipping/overlap).
- **Dark Mode (`1440×900`):** PASS — crisp contrast across all status/lag/mirror badges and action buttons.
- **Arabic RTL (`ar`, `<html dir="rtl" lang="ar">`, `1440×900`):** PASS — full RTL mirroring, right-to-left card order, logical accent borders, and zero untranslated English UI keys (`3,168` keys × `14` locales + RTL parity).
- **Runtime Hygiene:** **`0` JS console errors**, **`0` HTTP 4xx/5xx** across `50` requests (`/api/fleet/pods` -> `200 OK`), and strictly hidden (`enabled: false`) on Tier 0/1 repos.

---

## 3. Automated Test, Invariant & Companion Hub (`S5-08`) Verification

| Repository | Check | Result |
|---|---|---|
| `swarmcns/swarmcns` | Consolidated post-polish Wave 3 + regression pytest suite (`11` test files + live HTTP i18n test) | **PASS** (**`98 passed` + `1 passed` live HTTP = `99/99`** in `49.35s` + `0.87s`) |
| `swarmcns/swarmcns` | `node --check framework/site_assets/app.js` & `scripts/check_cns_invariants.py` | **PASS** (`0` violations across all tracked/Wave-3 files, `3,168` keys × `14` locales, packaging/trust/doc/AST/privacy/brand checks) |
| `swarmcns/swarmcns-hub` (`S5-08`) | `npm run lint:invariants` & `npm run typecheck` & `node --check public/app.js` | **PASS** (`45` files, `0` violations, `0` TypeScript errors, `0` inline styles / HTML sinks, `ALLOWED_HUB_HOSTS.size === 5`) |
| `swarmcns/swarmcns-hub` (`S5-08`) | `npm test` (real Miniflare D1 + R2) | **PASS** (`15/15` test files, **`144/144` tests passed** in `63.75s`, incl. `13/13` `tests/s508_budget_guards.test.ts`) |
| `swarmcns/swarmcns-hub` (`S5-08`) | `wrangler deploy --dry-run` (`production`, `staging`, `preview`) | **PASS** across all 3 environments (`3802.50 KiB / gzip: 1384.25 KiB`) |
| `swarmcns/hub-evaluator` (`S5-03`) | `python3 -m pytest -q` | **PASS** (**`101/101` tests passed** in `11.65s`) |

---

## 4. Adversarial Polish Round & Cold Cross-Model `@verifier`

- **Round-1 Adversarial Polish:** `audit-cross-seam` (Gemini Carbon Medium, `#12`) + `audit-skeptic` (Gemini Neon High, `#11`) surfaced `1 P0`, `6 P1`, and `8 P2` findings across both repos — **100% remediated and regression-tested** in Core (`9065b30b`, `abfc89af`) and Hub (`383d47a`).
- **Cold Cross-Model `@verifier`:** Independent Gemini Carbon Medium (`cold-verifier`, `#23` -> delta `#25` on Core `7a660503..4107bfba` and Hub `5d3f777..383d47a`) caught & verified resolution of final `1 P2` (`#hscStorageModeSel` `"federated_refs"` option) + `2 P3` (`PLATFORM_ARCHITECTURE_MAP.md` TOC anchor, `run_tiered_merge_train` `owns_paths` forwarding) -> **`VERDICT: PASS (P0: 0 | P1: 0 | P2: 0)`** (`0` findings on Hub, `0` findings on Core).

---

## 5. Local Verified Commits Across Companion Surfaces (Held Unpushed for Wave 4b)

| Repository | Local `main` Commit SHA(s) | Push / Deploy State |
|---|---|---|
| `swarmcns/swarmcns` | `0d0e4cbc` (`S5-01`), `899b116f` (`S5-02`), `7be1d9e1` (integration + `S5-03` receipt), `9065b30b` (`fix-core-ui`), `abfc89af` (`fix-core-mp`), `4107bfba` (Cold Verifier delta + E2E receipt) | **LOCAL ONLY** (`0` pushes, `0` tags) |
| `swarmcns/swarmcns-hub` | `383d47a` (`S5-08` `$200/mo` budget ceiling, `$50/$100/$150/$200` progressive alerts, soft-then-hard guards & `/admin` meter; `144/144` Miniflare tests PASS) | **LOCAL ONLY** (`0` remote migrations, `0` deploys, `0` pushes) |
| `swarmcns/hub-evaluator` | `124973dd` (`v1.2.0` Batch Heats + 2-of-3 Quorum; `101/101` pytest PASS) | **LOCAL ONLY** (`0` pushes, `0` tags) |
